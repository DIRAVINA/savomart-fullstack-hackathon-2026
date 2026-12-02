from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import BD_MANAGER, current_user, require
from ..db import get_db
from ..models import AreaReport, OsmPoi, User, utcnow
from ..serial import geojson, point, ts
from ..services import geo, jobs
from ..services.analysis import run_area_analysis
from ..services.stores import all_stores

router = APIRouter(prefix="/api/areas")


class AreaIn(BaseModel):
    name: str | None = Field(default=None, max_length=160)
    selection_type: str = Field(pattern="^(pincode|locality|cells)$")
    selection_value: str | None = None
    cells: list[str] | None = None


def summary(r: AreaReport):
    return {"id": r.id, "name": r.name, "status": r.status, "stage": r.stage, "progress": r.progress,
            "score": r.score, "grade": r.grade, "selection_type": r.selection_type,
            "selection_value": r.selection_value, "cells": r.cells, "center": point(r.center),
            "created_at": ts(r.created_at), "completed_at": ts(r.completed_at), "error": r.error,
            "rerun_of": r.rerun_of, "area_km2": (r.features or {}).get("area_km2")}


@router.post("")
def create(body: AreaIn, user: User = Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    try:
        res = geo.resolve_selection(db, body.selection_type, body.selection_value, body.cells)
    except geo.GeoError as e:
        raise HTTPException(422, str(e))
    lat, lon = geo.cells_center(res["cells"])
    r = AreaReport(name=(body.name or res["label"])[:160], selection_type=body.selection_type,
                   selection_value=body.selection_value, cells=res["cells"], boundary=geo.cells_wkt(res["cells"]),
                   center=geo.point_wkt(lat, lon), created_by=user.id,
                   data_sources=[{"name": "Area selection", "detail": res["method"], "fetched_at": None}])
    db.add(r)
    db.commit()
    jobs.submit(run_area_analysis, r.id)
    return summary(r)


@router.get("")
def list_reports(db: Session = Depends(get_db), _=Depends(current_user)):
    return [summary(r) for r in db.execute(select(AreaReport).order_by(AreaReport.id.desc())).scalars()]


@router.get("/compare")
def compare(ids: str = Query(...), db: Session = Depends(get_db), _=Depends(current_user)):
    out = []
    for i in [int(x) for x in ids.split(",") if x.strip().isdigit()][:4]:
        r = db.get(AreaReport, i)
        if r and r.status == "done":
            out.append({**summary(r), "breakdown": r.breakdown, "features": r.features, "hotspots": r.hotspots[:3]})
    return out


@router.get("/{rid}")
def detail(rid: int, db: Session = Depends(get_db), _=Depends(current_user)):
    r = db.get(AreaReport, rid)
    if not r:
        raise HTTPException(404, "Report not found")
    out = {**summary(r), "stage_log": r.stage_log, "boundary": geojson(r.boundary)}
    if r.status == "done":
        comps = db.execute(select(OsmPoi.name, OsmPoi.brand, OsmPoi.category, func.ST_Y(OsmPoi.geom), func.ST_X(OsmPoi.geom))
                           .join(AreaReport, func.ST_DWithin(func.Geography(OsmPoi.geom),
                                                             func.Geography(AreaReport.boundary), 300))
                           .where(OsmPoi.category.in_(["organised_grocery", "kirana"]), AreaReport.id == r.id)).all()
        out.update({
            "features": r.features, "breakdown": r.breakdown, "hotspots": r.hotspots, "cell_scores": r.cell_scores,
            "narrative": r.narrative, "narrative_source": r.narrative_source, "narrative_check": r.narrative_check,
            "data_sources": r.data_sources,
            "competitors": [{"name": c[0] or c[1], "category": c[2], "lat": c[3], "lon": c[4]} for c in comps],
            "stores": all_stores(db),
        })
    else:
        out["data_sources"] = r.data_sources
    return out


@router.post("/{rid}/retry")
def retry(rid: int, _=Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    r = db.get(AreaReport, rid)
    if not r:
        raise HTTPException(404)
    stuck = r.status == "queued" and (utcnow() - r.created_at).total_seconds() > 180
    if r.status != "failed" and not stuck:
        raise HTTPException(409, "Only failed (or stuck) analyses can be retried")
    r.status, r.progress, r.error = "queued", 0, None
    db.commit()
    jobs.submit(run_area_analysis, r.id)
    return summary(r)


@router.post("/{rid}/rerun")
def rerun(rid: int, user: User = Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    """New timestamped report for the same cells (old one is kept for comparison)."""
    old = db.get(AreaReport, rid)
    if not old:
        raise HTTPException(404)
    r = AreaReport(name=old.name, selection_type=old.selection_type, selection_value=old.selection_value,
                   cells=old.cells, boundary=old.boundary, center=old.center, created_by=user.id, rerun_of=old.id,
                   data_sources=[s for s in old.data_sources if s.get("name") == "Area selection"])
    db.add(r)
    db.commit()
    jobs.submit(run_area_analysis, r.id)
    return summary(r)
