"""M2 property evaluation: public data around the pin + what the executive captured
(+ catchment survey results when they exist) -> score, insights, risks, recommendation."""

from sqlalchemy import func, select, update

from ..db import SessionLocal
from ..models import (Activity, AreaReport, CatchmentRequest, OsmPoi, OsmRoad, Property, PropertyEvaluation,
                      PropertyEvent, utcnow)
from . import osm, stores
from .geo import haversine_m, pad_bbox
from .llm import grounded_summary
from .scoring import CURVES, pw

CITY_CENTRE = (13.0827, 80.2707)  # Chennai Central

# MOCK: no public rent dataset exists. Illustrative ₹/sq ft/month bands by distance from the
# city centre. Clearly labelled as mock in the UI and README.
MOCK_RENT_BANDS = [(5000, 120), (10000, 90), (18000, 65), (10 ** 9, 45)]

FLOOR_SCORE = {"ground": 100, "ground_plus_first": 85, "first": 35, "basement": 25, "other": 20}


def mock_rent_benchmark(lat, lon):
    d = haversine_m(lat, lon, *CITY_CENTRE)
    for limit, rate in MOCK_RENT_BANDS:
        if d <= limit:
            return rate, round(d)


def _pt(lat, lon):
    return func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)


def property_features(db, lat, lon):
    pt = _pt(lat, lon)
    gpt = func.Geography(pt)

    def count_within(m, cats):
        return dict(db.execute(select(OsmPoi.category, func.count()).where(
            OsmPoi.category.in_(cats), func.ST_DWithin(func.Geography(OsmPoi.geom), gpt, m)).group_by(OsmPoi.category)).all())

    c500 = count_within(500, ["daily_needs", "education", "health", "finance", "worship", "office", "transit", "kirana", "food"])
    c1k = count_within(1000, ["organised_grocery", "kirana"])
    comp = db.execute(select(OsmPoi.name, OsmPoi.brand, func.ST_Distance(func.Geography(OsmPoi.geom), gpt).label("d"),
                             func.ST_Y(OsmPoi.geom), func.ST_X(OsmPoi.geom))
                      .where(OsmPoi.category == "organised_grocery",
                             func.ST_DWithin(func.Geography(OsmPoi.geom), gpt, 1500))
                      .order_by("d").limit(8)).all()
    buf = func.ST_Buffer(gpt, 500)
    lane_m = db.scalar(select(func.sum(func.ST_Length(func.Geography(
        func.ST_Intersection(OsmRoad.geom, func.Geometry(buf)))))).where(
        OsmRoad.road_class == "lane", func.ST_DWithin(func.Geography(OsmRoad.geom), gpt, 500))) or 0
    main = db.execute(select(OsmRoad.name, OsmRoad.highway, func.ST_Distance(func.Geography(OsmRoad.geom), gpt).label("d"))
                      .where(OsmRoad.road_class.in_(["major", "connector"]),
                             func.ST_DWithin(func.Geography(OsmRoad.geom), gpt, 800)).order_by("d").limit(1)).first()
    near_road = db.execute(select(OsmRoad.name, OsmRoad.highway, func.ST_Distance(func.Geography(OsmRoad.geom), gpt).label("d"))
                           .where(func.ST_DWithin(func.Geography(OsmRoad.geom), gpt, 150)).order_by("d").limit(1)).first()
    anchors = sum(c500.get(k, 0) for k in ("daily_needs", "education", "health", "finance", "worship", "office"))
    return {
        "anchors_500m": anchors,
        "counts_500m": c500,
        "organised_1km": c1k.get("organised_grocery", 0),
        "kirana_1km": c1k.get("kirana", 0),
        "competitors": [{"name": r[0] or r[1] or "Unnamed supermarket", "distance_m": round(r[2]), "lat": r[3], "lon": r[4]}
                        for r in comp],
        "lane_km_500m": round(lane_m / 1000, 2),
        "nearest_main_road": {"name": main[0], "highway": main[1], "distance_m": round(main[2])} if main else None,
        "nearest_road": {"name": near_road[0], "highway": near_road[1], "distance_m": round(near_road[2])} if near_road else None,
    }


def evaluate(db, prop: Property, lat, lon, f, bc, stores_meta, area_report, catchment):
    d = prop.details or {}
    items, insights, risks, blockers = [], [], [], []

    # ---------------- location
    bld_density = None
    if bc and bc.get("count"):
        bld_density = round(bc["count"] / 1.0)  # count is for a 1 km x 1 km box around the pin -> per km2
    dem_lane = pw(f["lane_km_500m"], [(0, 0), (2, 35), (5, 70), (8, 100)])
    dem_bld = pw(bld_density, CURVES["bld_per_km2"])
    demand = dem_lane if dem_bld is None else (dem_lane + dem_bld) / 2
    anch = pw(f["anchors_500m"], [(0, 0), (5, 40), (15, 75), (30, 100)])
    main_d = f["nearest_main_road"]["distance_m"] if f["nearest_main_road"] else 1000
    vis = pw(main_d, [(0, 100), (30, 95), (100, 70), (300, 35), (600, 10)])
    location = 0.4 * demand + 0.3 * anch + 0.3 * vis

    # ---------------- site (executive-captured)
    sqft, front, floor = d.get("carpet_sqft"), d.get("frontage_ft"), d.get("floor")
    size_s = pw(sqft, [(0, 0), (800, 20), (1500, 60), (2000, 90), (4000, 100), (6000, 80), (9000, 50)])
    front_s = pw(front, [(0, 0), (10, 15), (20, 55), (30, 85), (40, 100)])
    floor_s = FLOOR_SCORE.get(floor) if floor else None
    park_s = pw(d.get("parking_slots"), [(0, 30), (2, 60), (5, 90), (10, 100)])
    power_s = pw(d.get("power_kva"), [(0, 30), (15, 60), (25, 90), (40, 100)])
    parts = [(size_s, .35), (front_s, .25), (floor_s, .2), (park_s, .1), (power_s, .1)]
    known = [(s, w) for s, w in parts if s is not None]
    site = sum(s * w for s, w in known) / sum(w for _, w in known) if known else 40
    missing_site = [n for (s, _), n in zip(parts, ["carpet area", "frontage", "floor", "parking", "power load"]) if s is None]

    # ---------------- commercial
    bench, centre_d = mock_rent_benchmark(lat, lon)
    rent = d.get("rent_monthly")
    rent_psf = round(rent / sqft, 1) if rent and sqft else None
    if rent_psf:
        ratio = rent_psf / bench
        commercial = pw(ratio, [(0.5, 100), (0.8, 90), (1.0, 75), (1.2, 50), (1.5, 20), (2.0, 0)])
    else:
        ratio, commercial = None, 40.0

    # ---------------- network & competition
    comp_s = pw(f["organised_1km"], [(0, 100), (1, 75), (2, 50), (4, 20), (6, 5)])
    nearest = stores.nearest_stores(db, lat, lon, 1) if stores_meta.get("count") else []
    sav_d = nearest[0]["distance_m"] if nearest else None
    sav_s = pw(sav_d, CURVES["savomart_nearest_m"]) if sav_d is not None else 50.0
    network = 0.5 * comp_s + 0.5 * sav_s

    # ---------------- catchment (M3 survey), if any
    cat_s = None
    if catchment and catchment.insights:
        ci = catchment.insights
        hh = pw(ci.get("households_estimated"), [(0, 10), (1500, 40), (4000, 75), (8000, 100)])
        aff = pw(ci.get("affluence_avg"), [(1, 20), (2.5, 60), (4, 100)])
        cat_s = 0.65 * hh + 0.35 * aff if aff is not None else hh

    if cat_s is None:
        weights = {"location": .35, "site": .25, "commercial": .15, "network": .25}
    else:
        weights = {"location": .25, "catchment": .20, "site": .20, "commercial": .15, "network": .20}

    def add(key, label, sub, inputs, why):
        items.append({"key": key, "label": label, "weight": weights[key], "score": round(sub, 1),
                      "contribution": round(sub * weights[key], 1), "inputs": inputs, "explanation": why})

    add("location", "Location & visibility", location, [
        {"label": "Residential lane km within 500 m", "value": f["lane_km_500m"], "curve_score": round(dem_lane, 1), "source": "OSM"},
        {"label": "OSM buildings per km² (500 m bbox)", "value": bld_density, "curve_score": dem_bld, "source": "OSM"},
        {"label": "Daily-need anchors within 500 m", "value": f["anchors_500m"], "curve_score": round(anch, 1), "source": "OSM"},
        {"label": "Distance to nearest main road (m)", "value": main_d if f["nearest_main_road"] else None,
         "curve_score": round(vis, 1), "source": "OSM"},
    ], "Homes and daily-need anchors within a 500 m walk, and how visible the site is from a main road.")
    if cat_s is not None:
        add("catchment", "Catchment survey", cat_s, [
            {"label": "Households estimated (survey)", "value": catchment.insights.get("households_estimated"),
             "curve_score": None, "source": f"Catchment study #{catchment.id}"},
            {"label": "Average affluence (1-5)", "value": catchment.insights.get("affluence_avg"), "curve_score": None,
             "source": f"Catchment study #{catchment.id}"},
        ], "Ground-truth from the lane-by-lane survey replaces part of the OSM demand proxy.")
    add("site", "Site suitability", site, [
        {"label": "Carpet area (sq ft)", "value": sqft, "curve_score": size_s, "source": "Field capture"},
        {"label": "Frontage (ft)", "value": front, "curve_score": front_s, "source": "Field capture"},
        {"label": "Floor", "value": floor, "curve_score": floor_s, "source": "Field capture"},
        {"label": "Parking slots", "value": d.get("parking_slots"), "curve_score": park_s, "source": "Field capture"},
        {"label": "Power load (kVA)", "value": d.get("power_kva"), "curve_score": power_s, "source": "Field capture"},
    ], "A neighbourhood store needs ~1,500–4,000 sq ft at ground level with 20+ ft of frontage.")
    add("commercial", "Rent vs benchmark", commercial, [
        {"label": "Rent (₹/sq ft/month)", "value": rent_psf, "curve_score": None, "source": "Field capture"},
        {"label": "MOCK benchmark (₹/sq ft/month)", "value": bench, "curve_score": None,
         "source": f"MOCK band by distance from city centre ({centre_d} m)"},
        {"label": "Rent / benchmark", "value": round(ratio, 2) if ratio else None, "curve_score": round(commercial, 1), "source": "Derived"},
    ], "Rent compared with an illustrative MOCK benchmark (no public rent data exists)."
       + ("" if rent_psf else " Rent or area missing, so this factor is held at 40."))
    add("network", "Competition & network fit", network, [
        {"label": "Organised grocery within 1 km", "value": f["organised_1km"], "curve_score": round(comp_s, 1), "source": "OSM"},
        {"label": "Nearest Savomart (m)", "value": sav_d, "curve_score": round(sav_s, 1), "source": "Savomart Stores API"},
    ], "Avoid stacking on organised competitors or cannibalising an existing Savomart.")

    score = round(sum(i["contribution"] for i in items), 1)

    # ---------------- insights / risks / blockers
    if f["anchors_500m"] >= 10:
        insights.append(f"{f['anchors_500m']} daily-need anchors within 500 m: strong repeat footfall.")
    if f["nearest_main_road"] and f["nearest_main_road"]["distance_m"] <= 40:
        insights.append(f"On or beside {f['nearest_main_road']['name'] or 'a main road'} ({f['nearest_main_road']['highway']}).")
    if f["organised_1km"] == 0:
        insights.append("No organised supermarket mapped within 1 km.")
    if rent_psf and ratio <= 0.9:
        insights.append(f"Rent ₹{rent_psf}/sq ft is below the mock benchmark of ₹{bench}.")
    if area_report:
        insights.append(f"Inside analysed area '{area_report.name}' (fitness {area_report.score}, {area_report.grade}).")
    if cat_s is not None:
        insights.append(f"Catchment survey: ~{catchment.insights.get('households_estimated')} households, "
                        f"affluence {catchment.insights.get('affluence_avg')}/5.")

    if sav_d is not None and sav_d < 700:
        blockers.append(f"Only {sav_d} m from an existing Savomart: high cannibalisation risk.")
    elif sav_d is not None and sav_d < 1500:
        risks.append(f"Existing Savomart {sav_d} m away: some cannibalisation.")
    if sqft and sqft < 800:
        blockers.append(f"Carpet area {sqft} sq ft is too small for the store format.")
    if front is not None and front < 10:
        blockers.append(f"Frontage of {front} ft gives almost no visibility.")
    if floor in ("basement", "other"):
        blockers.append(f"Floor '{floor}' is unsuitable for a walk-in grocery store.")
    elif floor == "first":
        risks.append("First-floor unit: walk-in conversion will suffer.")
    if f["organised_1km"] >= 3:
        risks.append(f"{f['organised_1km']} organised grocery stores within 1 km.")
    if rent_psf and ratio >= 1.3:
        risks.append(f"Rent ₹{rent_psf}/sq ft is {ratio:.1f}× the mock benchmark.")
    if not rent:
        risks.append("Rent not captured: commercial viability unknown.")
    if missing_site:
        risks.append("Missing site details: " + ", ".join(missing_site) + ".")
    if f["lane_km_500m"] < 1.5:
        risks.append("Thin residential lane network within 500 m (low catchment density).")
    for q in prop.quality_flags or []:
        risks.append("Data quality: " + q["message"])

    data_gaps = (not rent) or len(missing_site) >= 2 or any(q.get("severity") == "high" for q in prop.quality_flags or [])
    if blockers:
        rec = "REJECT"
    elif score >= 68 and not data_gaps:
        rec = "PROCEED"
    else:
        rec = "REVIEW"
    return score, rec, items, insights, blockers + risks, {"sav_nearest_m": sav_d, "rent_psf": rent_psf,
                                                            "rent_benchmark_mock": bench, "bld_per_km2_500m": bld_density}


def run_property_evaluation(property_id: int, trigger: str = "onboard"):
    db = SessionLocal()
    prop = db.get(Property, property_id)
    if not prop:
        return
    try:
        prop.eval_status = "running"
        db.commit()
        lat, lon = db.execute(select(func.ST_Y(Property.location), func.ST_X(Property.location))
                              .where(Property.id == property_id)).one()
        bbox = pad_bbox((lat, lon, lat, lon), 1600)
        prov = osm.ensure_osm(db, bbox)
        bc = osm.building_count(db, pad_bbox((lat, lon, lat, lon), 500))
        sm = stores.refresh_stores(db)
        f = property_features(db, lat, lon)
        area = db.execute(select(AreaReport).where(
            AreaReport.status == "done", func.ST_Contains(AreaReport.boundary, _pt(lat, lon)))
            .order_by(AreaReport.completed_at.desc()).limit(1)).scalar_one_or_none()
        if area and prop.report_id is None:
            prop.report_id = area.id
        catchment = _catchment_for(db, prop, lat, lon)
        score, rec, items, insights, risks, extra = evaluate(db, prop, lat, lon, f, bc, sm, area, catchment)
        f.update(extra)
        fallback = (f"{prop.title} scores {score}/100 → {rec}. "
                    + (" ".join(insights[:2]) + " " if insights else "")
                    + ("Key risk: " + risks[0] if risks else "No major risks flagged."))
        facts = {"property": prop.title, "score": score, "recommendation": rec, "insights": insights, "risks": risks,
                 "breakdown": [{k: b[k] for k in ("label", "score", "inputs")} for b in items],
                 "captured_details": prop.details}
        text, src, check = grounded_summary(
            "In 3-4 sentences tell the BD manager whether to move this property forward and why, "
            "naming the single biggest risk.", facts, fallback)
        version = (db.scalar(select(func.max(PropertyEvaluation.version)).where(
            PropertyEvaluation.property_id == property_id)) or 0) + 1
        sources = [
            {"name": "OpenStreetMap via Overpass" if prov["source"] == "overpass" else "SYNTHETIC OSM (OFFLINE_DEMO)",
             "fetched_at": prov["fetched_at"]},
            {"name": "Savomart Stores API", "fetched_at": sm.get("fetched_at"), "detail": sm.get("status")},
            {"name": "MOCK rent benchmark", "fetched_at": None, "detail": "illustrative bands, not real data"},
        ]
        if catchment:
            sources.append({"name": f"Catchment study #{catchment.id}",
                            "fetched_at": catchment.completed_at.isoformat() if catchment.completed_at else None})
        db.add(PropertyEvaluation(property_id=property_id, version=version, trigger=trigger, score=score,
                                  recommendation=rec, breakdown=items, insights=insights, risks=risks, features=f,
                                  narrative=text, narrative_source=src, narrative_check=check,
                                  catchment_id=catchment.id if catchment else None, data_sources=sources))
        prev = prop.latest_score
        prop.latest_score, prop.latest_recommendation, prop.eval_status = score, rec, "done"
        db.add(PropertyEvent(property_id=property_id, actor_id=None, action="evaluated",
                             note=f"v{version} ({trigger}): {score} → {rec}"
                                  + (f" (was {prev})" if prev is not None and trigger != "onboard" else "")))
        db.add(Activity(target_role="bd_manager", kind="property_evaluated",
                        message=f"{prop.code} {prop.title}: evaluation v{version} {score} → {rec}",
                        link=f"/properties/{prop.id}"))
        db.commit()
    except Exception as e:
        db.rollback()
        db.execute(update(Property).where(Property.id == property_id).values(eval_status="failed"))
        db.add(PropertyEvent(property_id=property_id, action="evaluation_failed", note=str(e)[:300]))
        db.commit()
        raise
    finally:
        db.close()


def _catchment_for(db, prop, lat, lon):
    """Most recent completed/reused catchment study for this property, or one whose area covers it."""
    q = select(CatchmentRequest).where(CatchmentRequest.status.in_(["completed", "reused"]))
    own = db.execute(q.where(CatchmentRequest.property_id == prop.id)
                     .order_by(CatchmentRequest.completed_at.desc()).limit(1)).scalar_one_or_none()
    if own:
        return own
    return db.execute(q.where(func.ST_Contains(CatchmentRequest.boundary, _pt(lat, lon)))
                      .order_by(CatchmentRequest.completed_at.desc()).limit(1)).scalar_one_or_none()
