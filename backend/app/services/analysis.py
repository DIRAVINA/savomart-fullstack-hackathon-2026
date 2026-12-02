"""M1 virtual area analysis job."""

from sqlalchemy import update

from ..db import SessionLocal
from ..models import Activity, AreaReport, utcnow
from . import osm, scoring, stores
from .geo import cells_bbox
from .llm import grounded_summary

STAGES = [
    ("osm", "Downloading OpenStreetMap shops, amenities & roads", 15),
    ("buildings", "Counting building footprints", 45),
    ("stores", "Loading Savomart store network", 60),
    ("features", "Measuring the area (PostGIS)", 70),
    ("score", "Scoring & finding scouting hotspots", 80),
    ("summary", "Writing the summary", 90),
]


def _stage(db, report, key):
    label, pct = next((l, p) for k, l, p in STAGES if k == key)
    report.stage, report.progress = label, pct
    report.stage_log = list(report.stage_log or []) + [{"stage": label, "at": utcnow().isoformat()}]
    db.commit()


def run_area_analysis(report_id: int):
    db = SessionLocal()
    report = db.get(AreaReport, report_id)
    if not report:
        return
    try:
        report.status, report.error, report.stage_log = "running", None, []
        db.commit()
        cells = report.cells
        bbox = cells_bbox(cells, pad_m=400)  # padding gives hotspots context across the edge
        sources = []

        _stage(db, report, "osm")
        prov = osm.ensure_osm(db, bbox)
        sources.append({"name": "OpenStreetMap via Overpass API" if prov["source"] == "overpass"
                        else "SYNTHETIC OSM-like data (OFFLINE_DEMO)", "fetched_at": prov["fetched_at"],
                        "detail": f"{prov.get('elements', '?')} elements; {'cached' if prov['cached'] else 'fresh download'}"
                                  + (f" from {prov['endpoint']}" if prov.get("endpoint") else ""),
                        "license": "© OpenStreetMap contributors, ODbL"})

        _stage(db, report, "buildings")
        bc = osm.building_count(db, cells_bbox(cells))
        sources.append({"name": "OSM building footprint count (Overpass)" if bc.get("source") == "overpass"
                        else "SYNTHETIC building count (OFFLINE_DEMO)" if bc.get("source") == "synthetic"
                        else "OSM building footprint count", "fetched_at": bc.get("fetched_at"),
                        "detail": f"{bc.get('count')} buildings in the area's bounding box" if bc.get("count")
                        else f"unavailable: {bc.get('error', '')}"})

        _stage(db, report, "stores")
        sm = stores.refresh_stores(db)
        sources.append({"name": "Savomart Stores API (operational stores)", "fetched_at": sm.get("fetched_at"),
                        "detail": f"{sm.get('count')} stores; status {sm.get('status')}"
                                  + (f" ({sm['error']})" if sm.get("error") else "")})

        _stage(db, report, "features")
        f = scoring.area_features(db, cells, building_count=bc, stores_meta=sm)
        # bbox count -> area count: scale by area ratio of hex union vs bbox (documented approximation)
        if f["buildings"]:
            from .geo import cells_geometry
            g = cells_geometry(cells)
            ratio = g.area / g.envelope.area
            f["buildings"] = round(f["buildings"] * ratio)
            f["bld_per_km2"] = round(f["buildings"] / f["area_km2"])
            f["buildings_note"] = f"bbox count scaled by hex-union/bbox area ratio {ratio:.2f}"
        if f["people"]["census_source"]:
            sources.append({"name": f["people"]["census_source"], "fetched_at": None, "detail": "Ward-level Census layer"})

        _stage(db, report, "score")
        score, grade, breakdown = scoring.score_area(f)
        hot, cell_scores = scoring.hotspots(db, cells)

        _stage(db, report, "summary")
        fallback = scoring.template_area_summary(report.name, score, grade, f, breakdown, hot)
        facts = {"area": report.name, "score": score, "grade": grade,
                 "breakdown": [{k: b[k] for k in ("label", "score", "weight", "inputs", "explanation")} for b in breakdown],
                 "features": {k: v for k, v in f.items() if k not in ("savomart_nearest",)},
                 "hotspots": [{k: h[k] for k in ("rank", "reasons", "score")} for h in hot]}
        text, src, check = grounded_summary(
            "Write a 4-6 sentence briefing for the BD manager: what this area is like (homes, businesses, "
            "amenities, competition, Savomart proximity), why it got this fitness grade, the main risk, and "
            "where executives should scout first (refer to hotspots by rank).", facts, fallback)

        report.features, report.score, report.grade = f, score, grade
        report.breakdown, report.hotspots, report.cell_scores = breakdown, hot, cell_scores
        report.narrative, report.narrative_source, report.narrative_check = text, src, check
        report.data_sources = sources
        report.status, report.stage, report.progress, report.completed_at = "done", "Complete", 100, utcnow()
        db.add(Activity(actor_id=None, target_user_id=report.created_by, kind="report_done",
                        message=f"Area report ready: {report.name} scored {score} ({grade})",
                        link=f"/areas/{report.id}"))
        db.commit()
    except Exception as e:
        db.rollback()
        msg = str(e) or e.__class__.__name__
        db.execute(update(AreaReport).where(AreaReport.id == report_id).values(
            status="failed", error=f"Failed during '{report.stage}': {msg[:400]}"))
        db.commit()
        raise
    finally:
        db.close()
