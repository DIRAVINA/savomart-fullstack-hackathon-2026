"""Area Fitness scoring (M1). Everything here is deterministic and explainable: each
sub-score is a piecewise-linear curve over a measured input, and the report stores every
input, curve output, weight and contribution so a manager can see how the number was built."""

from collections import defaultdict

import h3
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import CensusWard, OsmPoi, OsmRoad, SavomartStore
from .geo import FINE_RES, cells_wkt, children, haversine_m
from .osm import ANCHOR_CATEGORIES, CATEGORY_LABELS
from .stores import all_stores, nearest_stores


def pw(x, pts):
    """Piecewise-linear interpolation through (x, y) points; clamps at the ends."""
    if x is None:
        return None
    if x <= pts[0][0]:
        return float(pts[0][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return float(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
    return float(pts[-1][1])


# Curves are calibrated on typical Chennai neighbourhoods as mapped in OSM (dense residential
# areas like Velachery/Anna Nagar sit near the top, peri-urban fringe near the bottom).
CURVES = {
    "bld_per_km2": [(0, 0), (500, 35), (1500, 70), (3000, 90), (5000, 100)],
    "lane_km_per_km2": [(0, 0), (4, 30), (10, 65), (16, 85), (22, 100)],
    "anchors_per_km2": [(0, 0), (10, 40), (30, 70), (60, 90), (100, 100)],
    "major_km_per_km2": [(0, 10), (1, 45), (2.5, 80), (4, 100)],
    "transit_per_km2": [(0, 10), (3, 45), (8, 80), (15, 100)],
    "organised_per_km2": [(0, 90), (0.5, 80), (1.5, 55), (3, 30), (6, 10)],
    # distance to nearest existing Savomart: too close = cannibalisation, too far = off-network
    "savomart_nearest_m": [(0, 5), (800, 15), (1500, 45), (2500, 90), (5000, 100), (8000, 75), (15000, 45)],
}

AREA_WEIGHTS = {"demand": 0.30, "activity": 0.20, "access": 0.15, "competition": 0.15, "network": 0.20}


def grade_for(score):
    if score >= 75:
        return "Strong fit"
    if score >= 60:
        return "Promising"
    if score >= 45:
        return "Marginal"
    return "Weak fit"


def score_area(f: dict):
    """f = output of area_features(). Returns (score, grade, breakdown)."""
    items = []

    def add(key, label, sub, inputs, why):
        items.append({"key": key, "label": label, "weight": AREA_WEIGHTS[key], "score": round(sub, 1),
                      "contribution": round(sub * AREA_WEIGHTS[key], 1), "inputs": inputs, "explanation": why})

    d1 = pw(f.get("bld_per_km2"), CURVES["bld_per_km2"])
    d2 = pw(f["lane_km_per_km2"], CURVES["lane_km_per_km2"])
    demand = d2 if d1 is None else (d1 + d2) / 2
    add("demand", "Residential demand", demand, [
        {"label": "OSM buildings per km²", "value": f.get("bld_per_km2"), "curve_score": d1, "source": "OSM (Overpass count)"},
        {"label": "Residential lane km per km²", "value": f["lane_km_per_km2"], "curve_score": round(d2, 1), "source": "OSM roads"},
    ], "Dense homes and a fine mesh of residential lanes mean more households within walking/2-wheeler distance."
       + ("" if d1 is not None else " Building count unavailable, so lanes alone are used."))

    act = pw(f["anchors_per_km2"], CURVES["anchors_per_km2"])
    add("activity", "Daily-needs activity", act, [
        {"label": "Anchors per km² (pharmacy, bakery, school, clinic, bank, worship, office)",
         "value": f["anchors_per_km2"], "curve_score": round(act, 1), "source": "OSM POIs"},
    ], "Daily-need anchors generate the repeat footfall a neighbourhood grocery store lives on.")

    a1 = pw(f["major_km_per_km2"], CURVES["major_km_per_km2"])
    a2 = pw(f["transit_per_km2"], CURVES["transit_per_km2"])
    access = 0.6 * a1 + 0.4 * a2
    add("access", "Access & visibility", access, [
        {"label": "Main road km per km² (trunk/primary/secondary/tertiary)", "value": f["major_km_per_km2"],
         "curve_score": round(a1, 1), "source": "OSM roads"},
        {"label": "Bus stops / stations per km²", "value": f["transit_per_km2"], "curve_score": round(a2, 1), "source": "OSM POIs"},
    ], "Main-road frontage and transit stops bring passing trade and make the store easy to reach (60/40 weighting).")

    comp = pw(f["organised_per_km2"], CURVES["organised_per_km2"])
    add("competition", "Competition gap", comp, [
        {"label": "Organised grocery stores per km²", "value": f["organised_per_km2"], "curve_score": round(comp, 1),
         "source": "OSM shops (supermarket + branded chains)"},
        {"label": "Kiranas per km² (context only)", "value": f["kirana_per_km2"], "curve_score": None, "source": "OSM shops"},
    ], "Fewer organised supermarkets = more room for Savomart. Kiranas show demand but are not scored (OSM under-maps them).")

    if f.get("stores_available"):
        net = pw(f["savomart_nearest_m"], CURVES["savomart_nearest_m"])
        why = ("Sweet spot is 2.5–5 km from the nearest Savomart: close enough for supply-chain reach, "
               "far enough to avoid cannibalising an existing store.")
    else:
        net = 50.0
        why = "Savomart store list unavailable, so this factor is held neutral at 50."
    add("network", "Savomart network fit", net, [
        {"label": "Distance from area centre to nearest Savomart (m)", "value": f.get("savomart_nearest_m"),
         "curve_score": round(net, 1), "source": "Savomart Stores API"},
        {"label": "Savomart stores inside or within 2 km of the area", "value": f.get("savomart_within_2km"),
         "curve_score": None, "source": "Savomart Stores API"},
    ], why)

    score = round(sum(i["contribution"] for i in items), 1)
    return score, grade_for(score), items


# ------------------------------------------------------------------ feature extraction
def area_features(db: Session, cells, building_count=None, stores_meta=None):
    g = func.ST_GeomFromEWKT(cells_wkt(cells))
    area_km2 = float(db.scalar(select(func.ST_Area(func.Geography(g)) / 1e6)))

    counts = {k: 0 for k in CATEGORY_LABELS}
    counts.update(dict(db.execute(
        select(OsmPoi.category, func.count()).where(func.ST_Within(OsmPoi.geom, g)).group_by(OsmPoi.category)
    ).all()))

    road_km = {"major": 0.0, "connector": 0.0, "lane": 0.0}
    for cls, m in db.execute(
        select(OsmRoad.road_class, func.sum(func.ST_Length(func.Geography(func.ST_Intersection(OsmRoad.geom, g)))))
        .where(func.ST_Intersects(OsmRoad.geom, g)).group_by(OsmRoad.road_class)
    ).all():
        road_km[cls] = round((m or 0) / 1000, 2)

    anchors = sum(counts[c] for c in ANCHOR_CATEGORIES)
    centroid = db.execute(select(func.ST_Y(func.ST_Centroid(g)), func.ST_X(func.ST_Centroid(g)))).one()

    # People: Census wards if loaded (area-weighted), plus OSM place nodes that carry population tags
    census = db.execute(
        select(func.sum(CensusWard.population * func.ST_Area(func.Geography(func.ST_Intersection(CensusWard.geom, g)))
                        / func.ST_Area(func.Geography(CensusWard.geom))),
               func.sum(CensusWard.households * func.ST_Area(func.Geography(func.ST_Intersection(CensusWard.geom, g)))
                        / func.ST_Area(func.Geography(CensusWard.geom))),
               func.max(CensusWard.source))
        .where(func.ST_Intersects(CensusWard.geom, g))
    ).one()
    places = [
        {"name": n, "population": (t or {}).get("population"), "place": (t or {}).get("place")}
        for n, t in db.execute(select(OsmPoi.name, OsmPoi.tags).where(OsmPoi.category == "place",
                                                                      func.ST_Within(OsmPoi.geom, g))).all()
    ]

    stores_available = bool(stores_meta and stores_meta.get("count"))
    nearest = nearest_stores(db, centroid[0], centroid[1], 3) if stores_available else []
    within2 = db.scalar(select(func.count()).select_from(SavomartStore).where(
        func.ST_DWithin(func.Geography(SavomartStore.geom), func.Geography(g), 2000))) if stores_available else None

    bc = building_count.get("count") if building_count else None
    f = {
        "area_km2": round(area_km2, 2),
        "cells": len(cells),
        "centroid": {"lat": centroid[0], "lon": centroid[1]},
        "counts": counts,
        "road_km": road_km,
        "buildings": bc,
        "bld_per_km2": round(bc / area_km2) if bc else None,
        "lane_km_per_km2": round(road_km["lane"] / area_km2, 2),
        "major_km_per_km2": round((road_km["major"] + road_km["connector"]) / area_km2, 2),
        "anchors": anchors,
        "anchors_per_km2": round(anchors / area_km2, 1),
        "transit_per_km2": round(counts["transit"] / area_km2, 1),
        "organised_per_km2": round(counts["organised_grocery"] / area_km2, 2),
        "kirana_per_km2": round(counts["kirana"] / area_km2, 1),
        "stores_available": stores_available,
        "savomart_nearest_m": nearest[0]["distance_m"] if nearest else None,
        "savomart_nearest": nearest,
        "savomart_within_2km": within2,
        "people": {
            "census_population": round(census[0]) if census[0] else None,
            "census_households": round(census[1]) if census[1] else None,
            "census_source": census[2],
            "osm_places_with_population": places,
            "note": None if census[0] else (
                "No ward-level Census layer loaded (see scripts/ingest_census_wards.py); residential density "
                "is measured with OSM building and lane density as a proxy."),
        },
    }
    return f


def hotspots(db: Session, cells, stores=None, top=5):
    """Score every fine (res-9) cell inside the area; return the top non-adjacent ones."""
    fine = children(cells, FINE_RES)
    fine_set = set(fine)
    per = defaultdict(lambda: defaultdict(float))
    for h, cat, n in db.execute(select(OsmPoi.h3_9, OsmPoi.category, func.count())
                                .where(OsmPoi.h3_9.in_(fine)).group_by(OsmPoi.h3_9, OsmPoi.category)).all():
        per[h][cat] += n
    for h, cls, m in db.execute(select(OsmRoad.h3_9, OsmRoad.road_class, func.sum(OsmRoad.length_m))
                                .where(OsmRoad.h3_9.in_(fine)).group_by(OsmRoad.h3_9, OsmRoad.road_class)).all():
        per[h]["road_" + cls] += float(m or 0)
    stores = stores if stores is not None else all_stores(db)

    def ring_sum(c, key):
        return sum(per[x][key] for x in h3.grid_disk(c, 1))

    scored = {}
    for c in fine:
        lane = per[c]["road_lane"]
        anchors = sum(ring_sum(c, k) for k in ANCHOR_CATEGORIES)
        main = ring_sum(c, "road_major") + ring_sum(c, "road_connector")
        organised = ring_sum(c, "organised_grocery")
        lat, lon = h3.cell_to_latlng(c)
        near = min((haversine_m(lat, lon, s["lat"], s["lon"]) for s in stores), default=None)
        s = (0.40 * pw(lane, [(0, 0), (400, 40), (1000, 75), (1800, 100)])
             + 0.30 * pw(anchors, [(0, 0), (3, 40), (8, 75), (15, 100)])
             + 0.15 * pw(main, [(0, 20), (200, 60), (600, 100)])
             + 0.15 * (100 if organised == 0 else 45 if organised == 1 else 10))
        if near is not None and near < 1000:
            s *= 0.5
        scored[c] = {"score": round(s, 1), "lane_m": round(lane), "anchors_nearby": int(anchors),
                     "main_road_m_nearby": round(main), "organised_nearby": int(organised),
                     "savomart_m": round(near) if near is not None else None, "lat": lat, "lon": lon,
                     "kirana_nearby": int(ring_sum(c, "kirana"))}

    picked = []
    for c, v in sorted(scored.items(), key=lambda kv: -kv[1]["score"]):
        if len(picked) >= top or v["score"] <= 0:
            break
        if all(h3.grid_distance(c, p["cell"]) >= 3 for p in picked):
            reasons = []
            if v["lane_m"] >= 600:
                reasons.append(f"{v['lane_m']} m of residential lanes in the cell")
            if v["anchors_nearby"] >= 3:
                reasons.append(f"{v['anchors_nearby']} daily-need anchors within ~350 m")
            if v["main_road_m_nearby"] >= 200:
                reasons.append("main-road frontage nearby")
            if v["organised_nearby"] == 0:
                reasons.append("no organised supermarket within ~350 m")
            else:
                reasons.append(f"{v['organised_nearby']} organised competitor(s) within ~350 m")
            if v["savomart_m"] is not None and v["savomart_m"] < 1000:
                reasons.append(f"only {v['savomart_m']} m from an existing Savomart (score halved)")
            picked.append({"cell": c, "rank": len(picked) + 1, **v, "reasons": reasons})
    cell_scores = {c: v["score"] for c, v in scored.items() if c in fine_set}
    return picked, cell_scores


def template_area_summary(name, score, grade, f, breakdown, hot):
    best = max(breakdown, key=lambda b: b["score"])
    worst = min(breakdown, key=lambda b: b["score"])
    c = f["counts"]
    lines = [
        f"{name} scores {score}/100 ({grade}) across {f['area_km2']} km².",
        f"Strongest factor: {best['label']} ({best['score']}/100). Weakest: {worst['label']} ({worst['score']}/100).",
        f"OSM shows {c['organised_grocery']} organised grocery stores, {c['kirana']} kiranas, {f['anchors']} daily-need "
        f"anchors and {f['road_km']['lane']} km of residential lanes.",
    ]
    if f.get("savomart_nearest_m") is not None:
        lines.append(f"The nearest Savomart is {f['savomart_nearest_m']} m from the area centre.")
    else:
        lines.append("Savomart store locations were unavailable for this run.")
    if hot:
        lines.append(f"Scout first around hotspot #1 ({', '.join(hot[0]['reasons'][:2])}).")
    return " ".join(lines)
