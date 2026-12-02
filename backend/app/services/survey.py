"""M3 catchment survey operations: scoping, reuse, splitting into work units, roll-up."""

import math
from collections import Counter, defaultdict
from datetime import timedelta

import h3
from sqlalchemy import func, select, update

from ..config import get_settings
from ..db import SessionLocal
from ..models import (Activity, AreaReport, CatchmentRequest, Lane, LaneSurvey, OsmRoad, Property, PropertyEvent,
                      WorkUnit, utcnow)
from . import jobs, osm
from .geo import FINE_RES, cells_bbox, cells_wkt, children, disk_cells

SURVEY_CLASSES = ("lane", "connector")
UNIT_COLORS = ["#782B90", "#E6A800", "#2B8C8C", "#C0392B", "#3B5BDB", "#7A4E2D", "#2F9E44", "#D6336C", "#495057", "#1098AD"]
COVERED_CELL_SHARE = 0.7  # a cell counts as already surveyed if >=70% of its lane length has fresh data


def _fresh_cutoff():
    return utcnow() - timedelta(days=get_settings().catchment_fresh_days)


def scope_cells(db, req: CatchmentRequest, lat, lon):
    if req.target_type == "property":
        return disk_cells(lat, lon, req.radius_m or 1000, FINE_RES)
    rep = db.get(AreaReport, req.report_id)
    return children(rep.cells, FINE_RES)


def lane_lengths_by_cell(db, cells):
    out = defaultdict(float)
    for h, m in db.execute(select(OsmRoad.h3_9, func.sum(OsmRoad.length_m)).where(
            OsmRoad.h3_9.in_(cells), OsmRoad.road_class.in_(SURVEY_CLASSES)).group_by(OsmRoad.h3_9)).all():
        out[h] = float(m)
    return out


def fresh_surveyed_length_by_cell(db, cells, exclude_request=None):
    """Lane length per cell that already has a fresh survey record (from any earlier study)."""
    latest = (select(LaneSurvey.osm_id).where(LaneSurvey.h3_9.in_(cells), LaneSurvey.captured_at >= _fresh_cutoff())
              .distinct())
    if exclude_request:
        latest = latest.where(LaneSurvey.lane_id.in_(select(Lane.id).where(Lane.request_id != exclude_request)))
    out = defaultdict(float)
    for h, m in db.execute(select(OsmRoad.h3_9, func.sum(OsmRoad.length_m)).where(
            OsmRoad.osm_id.in_(latest), OsmRoad.road_class.in_(SURVEY_CLASSES)).group_by(OsmRoad.h3_9)).all():
        out[h] = float(m)
    return out


def reuse_decision(total_by_cell, surveyed_by_cell, threshold):
    """Pure function (unit-tested). Returns covered cells, cells to survey and coverage share."""
    covered, to_survey = [], []
    for c, total in total_by_cell.items():
        if total <= 0:
            continue
        (covered if surveyed_by_cell.get(c, 0) / total >= COVERED_CELL_SHARE else to_survey).append(c)
    total = sum(total_by_cell.values())
    cov_len = sum(total_by_cell[c] for c in covered)
    share = cov_len / total if total else 0
    return {"covered": sorted(covered), "to_survey": sorted(to_survey), "coverage": round(share, 3),
            "reuse_all": total > 0 and share >= threshold}


def prepare_catchment(request_id: int):
    db = SessionLocal()
    req = db.get(CatchmentRequest, request_id)
    try:
        lat, lon = db.execute(select(func.ST_Y(CatchmentRequest.center), func.ST_X(CatchmentRequest.center))
                              .where(CatchmentRequest.id == request_id)).one()
        cells = scope_cells(db, req, lat, lon)
        req.cells = cells
        req.boundary = cells_wkt(cells)
        db.commit()
        osm.ensure_osm(db, cells_bbox(cells, pad_m=100))

        totals = lane_lengths_by_cell(db, cells)
        surveyed = fresh_surveyed_length_by_cell(db, cells)
        dec = reuse_decision(totals, surveyed, get_settings().catchment_reuse_coverage)
        prior = db.execute(select(Lane.request_id).join(LaneSurvey, LaneSurvey.lane_id == Lane.id).where(
            LaneSurvey.h3_9.in_(dec["covered"]), LaneSurvey.captured_at >= _fresh_cutoff()).distinct()).scalars().all()
        req.reuse_info = {"coverage": dec["coverage"], "covered_cells": len(dec["covered"]),
                          "cells_to_survey": len(dec["to_survey"]), "prior_requests": sorted(set(prior)),
                          "policy": f"reuse lane data captured in the last {get_settings().catchment_fresh_days} days; "
                                    f"skip new survey if ≥{int(get_settings().catchment_reuse_coverage * 100)}% of lane length is covered",
                          "total_lane_km": round(sum(totals.values()) / 1000, 2)}
        req.reused_cells = dec["covered"]
        if dec["reuse_all"] or not dec["to_survey"]:
            req.survey_cells = []
            req.status = "reused" if dec["covered"] else "completed"
            db.commit()
            rollup(db, req)
            return
        req.survey_cells = dec["to_survey"]
        for r in db.execute(select(OsmRoad).where(OsmRoad.h3_9.in_(dec["to_survey"]),
                                                  OsmRoad.road_class.in_(SURVEY_CLASSES))).scalars():
            db.add(Lane(request_id=req.id, osm_id=r.osm_id, name=r.name, highway=r.highway, geom=r.geom,
                        length_m=r.length_m, h3_9=r.h3_9))
        req.status = "requested"
        db.add(Activity(target_role="survey_manager", kind="catchment_ready",
                        message=f"New catchment request #{req.id}: {req.title} "
                                f"({len(dec['to_survey'])} cells to survey, {int(dec['coverage'] * 100)}% reusable)",
                        link=f"/survey/requests/{req.id}"))
        db.commit()
    except Exception as e:
        db.rollback()
        db.execute(update(CatchmentRequest).where(CatchmentRequest.id == request_id).values(
            status="failed", error=str(e)[:400]))
        db.commit()
        raise
    finally:
        db.close()


def split_cells(cells_with_weight: dict, center, n: int):
    """Pure function (unit-tested): partition cells into n contiguous-ish, non-overlapping,
    load-balanced groups by sweeping around the centre (pie slices) and cutting at equal
    cumulative lane length. Every cell lands in exactly one group."""
    clat, clon = center
    items = []
    for c, w in cells_with_weight.items():
        lat, lon = h3.cell_to_latlng(c)
        ang = math.atan2(lat - clat, (lon - clon) * math.cos(math.radians(clat)))
        items.append((ang, math.hypot(lat - clat, lon - clon), c, max(w, 1.0)))
    items.sort()
    n = max(1, min(n, len(items)))
    total = sum(i[3] for i in items)
    groups, acc, k = [[] for _ in range(n)], 0.0, 0
    for idx, (_, _, c, w) in enumerate(items):
        remaining_items = len(items) - idx
        remaining_groups = n - k - 1
        if k < n - 1 and groups[k] and (acc + w / 2 > total * (k + 1) / n or remaining_items <= remaining_groups):
            k += 1
        groups[k].append(c)
        acc += w
    return [g for g in groups if g]


def plan_units(db, req: CatchmentRequest, n: int, commit: bool):
    totals = lane_lengths_by_cell(db, req.survey_cells)
    weights = {c: totals.get(c, 0.0) for c in req.survey_cells}
    lat, lon = db.execute(select(func.ST_Y(CatchmentRequest.center), func.ST_X(CatchmentRequest.center))
                          .where(CatchmentRequest.id == req.id)).one()
    groups = split_cells(weights, (lat, lon), n)
    lanes = db.execute(select(Lane).where(Lane.request_id == req.id)).scalars().all()
    by_cell = defaultdict(list)
    for ln in lanes:
        by_cell[ln.h3_9].append(ln)
    preview = []
    for i, g in enumerate(groups):
        ls = [ln for c in g for ln in by_cell[c]]
        preview.append({"name": f"Unit {chr(65 + i)}", "cells": g, "lane_count": len(ls),
                        "length_m": round(sum(ln.length_m for ln in ls)), "color": UNIT_COLORS[i % len(UNIT_COLORS)]})
    if commit:
        if db.scalar(select(func.count()).select_from(LaneSurvey).join(Lane).where(Lane.request_id == req.id)):
            raise ValueError("Survey data already captured; this request can no longer be re-split.")
        db.execute(update(Lane).where(Lane.request_id == req.id).values(unit_id=None))
        for u in db.execute(select(WorkUnit).where(WorkUnit.request_id == req.id)).scalars():
            db.delete(u)
        db.flush()
        for p in preview:
            u = WorkUnit(request_id=req.id, name=p["name"], cells=p["cells"], boundary=cells_wkt(p["cells"]),
                         lane_count=p["lane_count"], length_m=p["length_m"], color=p["color"])
            db.add(u)
            db.flush()
            for c in p["cells"]:
                for ln in by_cell[c]:
                    ln.unit_id = u.id
            p["id"] = u.id
        req.status = "planned"
        db.commit()
    return preview


def suggested_units(total_m: float):
    return max(1, min(10, math.ceil(total_m / 5000)))  # ~5 km of lanes per surveyor-day


def refresh_progress(db, req: CatchmentRequest):
    for u in db.execute(select(WorkUnit).where(WorkUnit.request_id == req.id)).scalars():
        counts = Counter(db.execute(select(Lane.status).where(Lane.unit_id == u.id)).scalars())
        done = counts["done"] + counts["skipped"]
        if u.lane_count and done >= u.lane_count:
            u.status = "done"
        elif done:
            u.status = "in_progress"
        elif u.assigned_to:
            u.status = "assigned"
    db.flush()
    units = db.execute(select(WorkUnit).where(WorkUnit.request_id == req.id)).scalars().all()
    if units and all(u.status == "done" for u in units):
        db.commit()
        rollup(db, req)
    elif any(u.status == "in_progress" for u in units) and req.status in ("planned", "requested"):
        req.status = "in_progress"
    db.commit()


def rollup(db, req: CatchmentRequest, final=True):
    """Aggregate the freshest survey of every lane in scope (this request's + reused ones)."""
    cells = req.cells
    roads = {r.osm_id: r for r in db.execute(select(OsmRoad).where(
        OsmRoad.h3_9.in_(cells), OsmRoad.road_class.in_(SURVEY_CLASSES))).scalars()}
    total_m = sum(r.length_m for r in roads.values())
    surveys = db.execute(select(LaneSurvey).where(LaneSurvey.osm_id.in_(list(roads)),
                                                  LaneSurvey.captured_at >= _fresh_cutoff())
                         .order_by(LaneSurvey.captured_at)).scalars().all()
    latest = {}
    for s in surveys:
        latest[s.osm_id] = s
    done = [s for s in latest.values() if s.status == "done"]
    skipped = [s for s in latest.values() if s.status == "skipped"]
    surveyed_m = sum(roads[s.osm_id].length_m for s in done)
    hh = sum(int(s.data.get("households") or 0) for s in done)
    per_km = hh / (surveyed_m / 1000) if surveyed_m else None
    aff_w = [(int(s.data["affluence"]), int(s.data.get("households") or 1)) for s in done if s.data.get("affluence")]
    mix = Counter(s.data.get("building_mix") for s in done if s.data.get("building_mix"))
    foot = Counter(s.data.get("footfall") for s in done if s.data.get("footfall"))
    organised = Counter(s.data.get("organised_store_name").strip().title() for s in done
                        if s.data.get("organised_store_name"))
    reused_from = sorted({rid for rid in db.execute(select(Lane.request_id).where(
        Lane.id.in_([s.lane_id for s in latest.values()]))).scalars()} - {req.id})
    insights = {
        "computed_at": utcnow().isoformat(),
        "final": final,
        "scope_lane_km": round(total_m / 1000, 2),
        "surveyed_lane_km": round(surveyed_m / 1000, 2),
        "coverage_pct": round(100 * surveyed_m / total_m, 1) if total_m else 0,
        "lanes_surveyed": len(done),
        "lanes_skipped": len(skipped),
        "households_observed": hh,
        "households_per_lane_km": round(per_km, 1) if per_km else None,
        "households_estimated": round(per_km * total_m / 1000) if per_km else None,
        "estimate_method": "households observed per surveyed lane-km × total lane-km in scope",
        "affluence_avg": round(sum(a * w for a, w in aff_w) / sum(w for _, w in aff_w), 2) if aff_w else None,
        "affluence_distribution": dict(Counter(a for a, _ in aff_w)),
        "building_mix": dict(mix),
        "apartment_share_pct": round(100 * (mix["apartments"] + mix["mixed"]) / sum(mix.values()), 1) if mix else None,
        "footfall": dict(foot),
        "kiranas_observed": sum(int(s.data.get("kirana_count") or 0) for s in done),
        "organised_stores_seen": dict(organised),
        "under_construction_lanes": sum(1 for s in done if s.data.get("under_construction")),
        "skip_reasons": dict(Counter(s.data.get("skip_reason") for s in skipped)),
        "reused_from_requests": reused_from,
        "fresh_window_days": get_settings().catchment_fresh_days,
    }
    req.insights = insights
    if final:
        if req.status not in ("reused",):
            req.status = "completed"
        req.completed_at = utcnow()
        db.add(Activity(target_user_id=req.requested_by, kind="catchment_done",
                        message=f"Catchment study #{req.id} ({req.title}) complete: "
                                f"~{insights['households_estimated']} households",
                        link=f"/catchments/{req.id}"))
    db.commit()
    if final:
        # roll the new ground truth into every property it covers (own property first)
        ids = set()
        if req.property_id:
            ids.add(req.property_id)
        ids.update(db.execute(select(Property.id).join(
            CatchmentRequest, func.ST_Contains(CatchmentRequest.boundary, Property.location))
            .where(CatchmentRequest.id == req.id)).scalars())
        from .property_eval import run_property_evaluation
        for pid in ids:
            db.add(PropertyEvent(property_id=pid, action="catchment_linked",
                                 note=f"Catchment study #{req.id} completed; re-evaluating"))
            db.commit()
            jobs.submit(run_property_evaluation, pid, f"catchment #{req.id}")
    return insights
