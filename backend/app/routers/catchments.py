from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from geoalchemy2.shape import to_shape
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import BD_MANAGER, SURVEY_EXEC, SURVEY_MANAGER, current_user, require
from ..db import get_db
from ..models import (Activity, AreaReport, CatchmentRequest, Lane, LaneSurvey, Property, PropertyEvent, User,
                      WorkUnit, utcnow)
from ..serial import geojson, point, ts
from ..services import jobs, survey

router = APIRouter(prefix="/api")


class CatchmentIn(BaseModel):
    target_type: str = Field(pattern="^(property|area)$")
    property_id: int | None = None
    report_id: int | None = None
    radius_m: int = Field(default=1000, ge=300, le=2500)
    notes: str | None = None
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")
    due_date: str | None = None


def lane_progress(db, req_id):
    c = Counter(db.execute(select(Lane.status).where(Lane.request_id == req_id)).scalars())
    km = dict(db.execute(select(Lane.status, func.sum(Lane.length_m)).where(Lane.request_id == req_id)
                         .group_by(Lane.status)).all())
    total = sum(c.values())
    return {"total": total, "done": c["done"], "skipped": c["skipped"], "pending": c["pending"],
            "pct": round(100 * (c["done"] + c["skipped"]) / total) if total else (100 if total == 0 else 0),
            "km_total": round(sum(km.values()) / 1000, 2) if km else 0, "km_done": round((km.get("done") or 0) / 1000, 2)}


def req_summary(r: CatchmentRequest, db):
    u = db.get(User, r.requested_by)
    return {"id": r.id, "title": r.title, "target_type": r.target_type, "property_id": r.property_id,
            "report_id": r.report_id, "status": r.status, "priority": r.priority, "due_date": r.due_date,
            "radius_m": r.radius_m, "center": point(r.center), "requested_by": u.name if u else None,
            "created_at": ts(r.created_at), "completed_at": ts(r.completed_at), "notes": r.notes,
            "reuse_info": r.reuse_info, "error": r.error, "progress": lane_progress(db, r.id),
            "households_estimated": (r.insights or {}).get("households_estimated")}


@router.post("/catchments")
def create(body: CatchmentIn, user: User = Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    if body.target_type == "property":
        p = db.get(Property, body.property_id or 0)
        if not p:
            raise HTTPException(422, "Property not found")
        open_ = db.scalar(select(CatchmentRequest.id).where(
            CatchmentRequest.property_id == p.id,
            CatchmentRequest.status.in_(["preparing", "requested", "planned", "in_progress"])))
        if open_:
            raise HTTPException(409, f"Catchment request #{open_} is already open for this property")
        center, title = p.location, f"{p.code} {p.title} ({body.radius_m} m)"
    else:
        rep = db.get(AreaReport, body.report_id or 0)
        if not rep or rep.status != "done":
            raise HTTPException(422, "Area report not found or not complete")
        center, title = rep.center, f"Area: {rep.name}"
    r = CatchmentRequest(target_type=body.target_type, property_id=body.property_id if body.target_type == "property" else None,
                         report_id=body.report_id if body.target_type == "area" else None, title=title[:160],
                         center=center, radius_m=body.radius_m if body.target_type == "property" else None,
                         notes=body.notes, priority=body.priority, due_date=body.due_date, requested_by=user.id)
    db.add(r)
    db.flush()
    if body.target_type == "property":
        p = db.get(Property, body.property_id)
        prev = p.stage
        if prev in ("SHORTLISTED", "SITE_VISIT"):
            p.stage = "CATCHMENT_STUDY"
        db.add(PropertyEvent(property_id=p.id, actor_id=user.id, action="catchment_requested", from_stage=prev,
                             to_stage=p.stage if p.stage != prev else None, note=f"Catchment request #{r.id}"))
    db.commit()
    jobs.submit(survey.prepare_catchment, r.id)
    return req_summary(r, db)


@router.get("/catchments")
def list_requests(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return [req_summary(r, db) for r in db.execute(select(CatchmentRequest).order_by(CatchmentRequest.id.desc())).scalars()]


@router.get("/catchments/{rid}")
def detail(rid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.get(CatchmentRequest, rid)
    if not r:
        raise HTTPException(404)
    users = {u.id: u.name for u in db.execute(select(User)).scalars()}
    units = []
    for u in db.execute(select(WorkUnit).where(WorkUnit.request_id == rid).order_by(WorkUnit.id)).scalars():
        c = Counter(db.execute(select(Lane.status).where(Lane.unit_id == u.id)).scalars())
        units.append({"id": u.id, "name": u.name, "color": u.color, "status": u.status, "assigned_to": u.assigned_to,
                      "assignee": users.get(u.assigned_to), "lane_count": u.lane_count, "length_m": u.length_m,
                      "done": c["done"], "skipped": c["skipped"], "cells": u.cells, "boundary": geojson(u.boundary)})
    total_m = db.scalar(select(func.sum(Lane.length_m)).where(Lane.request_id == rid)) or 0
    return {**req_summary(r, db), "cells": r.cells, "survey_cells": r.survey_cells, "reused_cells": r.reused_cells,
            "boundary": geojson(r.boundary), "insights": r.insights, "units": units,
            "suggested_units": survey.suggested_units(total_m),
            "property": {"id": r.property_id, "code": db.get(Property, r.property_id).code} if r.property_id else None}


@router.get("/catchments/{rid}/lanes")
def lanes(rid: int, _=Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for ln in db.execute(select(Lane).where(Lane.request_id == rid)).scalars():
        out.append({"id": ln.id, "unit_id": ln.unit_id, "name": ln.name, "status": ln.status,
                    "length_m": ln.length_m, "coords": [[y, x] for x, y in to_shape(ln.geom).coords]})
    return out


class PlanIn(BaseModel):
    units: int = Field(ge=1, le=12)
    commit: bool = False


@router.post("/catchments/{rid}/plan")
def plan(rid: int, body: PlanIn, _=Depends(require(SURVEY_MANAGER)), db: Session = Depends(get_db)):
    r = db.get(CatchmentRequest, rid)
    if not r:
        raise HTTPException(404)
    if r.status not in ("requested", "planned"):
        raise HTTPException(409, f"Request is '{r.status}'; it can only be split before field work starts")
    try:
        return survey.plan_units(db, r, body.units, body.commit)
    except ValueError as e:
        raise HTTPException(409, str(e))


class AssignIn(BaseModel):
    user_id: int


@router.post("/catchments/{rid}/units/{uid}/assign")
def assign(rid: int, uid: int, body: AssignIn, me: User = Depends(require(SURVEY_MANAGER)), db: Session = Depends(get_db)):
    u = db.get(WorkUnit, uid)
    ex = db.get(User, body.user_id)
    if not u or u.request_id != rid:
        raise HTTPException(404)
    if not ex or ex.role != SURVEY_EXEC:
        raise HTTPException(422, "Assign to a survey executive")
    u.assigned_to = ex.id
    if u.status == "unassigned":
        u.status = "assigned"
    r = db.get(CatchmentRequest, rid)
    db.add(Activity(actor_id=me.id, target_user_id=ex.id, kind="unit_assigned",
                    message=f"{me.name} assigned you {u.name} of '{r.title}' ({u.lane_count} lanes, "
                            f"{u.length_m / 1000:.1f} km)", link=f"/field/units/{u.id}"))
    db.commit()
    return {"ok": True}


@router.post("/catchments/{rid}/auto-assign")
def auto_assign(rid: int, me: User = Depends(require(SURVEY_MANAGER)), db: Session = Depends(get_db)):
    """Give each unassigned unit to the survey executive with the least open lane-km."""
    execs = db.execute(select(User).where(User.role == SURVEY_EXEC)).scalars().all()
    if not execs:
        raise HTTPException(422, "No survey executives")
    load = {e.id: db.scalar(select(func.coalesce(func.sum(Lane.length_m), 0)).join(WorkUnit, Lane.unit_id == WorkUnit.id)
                            .where(WorkUnit.assigned_to == e.id, Lane.status == "pending")) or 0 for e in execs}
    units = db.execute(select(WorkUnit).where(WorkUnit.request_id == rid, WorkUnit.assigned_to.is_(None))
                       .order_by(WorkUnit.length_m.desc())).scalars().all()
    for u in units:
        eid = min(load, key=load.get)
        u.assigned_to, u.status = eid, "assigned"
        load[eid] += u.length_m
        db.add(Activity(actor_id=me.id, target_user_id=eid, kind="unit_assigned",
                        message=f"You've been assigned {u.name} ({u.lane_count} lanes)", link=f"/field/units/{u.id}"))
    db.commit()
    return {"assigned": len(units)}


class RollupIn(BaseModel):
    final: bool = False


@router.post("/catchments/{rid}/rollup")
def rollup(rid: int, body: RollupIn, _=Depends(require(SURVEY_MANAGER, BD_MANAGER)), db: Session = Depends(get_db)):
    r = db.get(CatchmentRequest, rid)
    if not r:
        raise HTTPException(404)
    if r.status in ("preparing", "failed"):
        raise HTTPException(409, "Nothing to roll up yet")
    return survey.rollup(db, r, final=body.final)


@router.post("/catchments/{rid}/retry")
def retry(rid: int, _=Depends(require(BD_MANAGER, SURVEY_MANAGER)), db: Session = Depends(get_db)):
    r = db.get(CatchmentRequest, rid)
    if not r or r.status != "failed":
        raise HTTPException(409, "Only failed requests can be retried")
    r.status, r.error = "preparing", None
    db.commit()
    jobs.submit(survey.prepare_catchment, rid)
    return {"ok": True}


# ------------------------------------------------------------------ field app
@router.get("/field/units")
def my_units(me: User = Depends(require(SURVEY_EXEC)), db: Session = Depends(get_db)):
    out = []
    for u in db.execute(select(WorkUnit).where(WorkUnit.assigned_to == me.id).order_by(WorkUnit.id.desc())).scalars():
        r = db.get(CatchmentRequest, u.request_id)
        c = Counter(db.execute(select(Lane.status).where(Lane.unit_id == u.id)).scalars())
        out.append({"id": u.id, "name": u.name, "status": u.status, "request_id": r.id, "request_title": r.title,
                    "due_date": r.due_date, "priority": r.priority, "lane_count": u.lane_count, "length_m": u.length_m,
                    "done": c["done"], "skipped": c["skipped"], "color": u.color})
    return out


@router.get("/field/units/{uid}")
def unit_detail(uid: int, me: User = Depends(require(SURVEY_EXEC, SURVEY_MANAGER)), db: Session = Depends(get_db)):
    u = db.get(WorkUnit, uid)
    if not u or (me.role == SURVEY_EXEC and u.assigned_to != me.id):
        raise HTTPException(404, "Unit not found or not assigned to you")
    r = db.get(CatchmentRequest, u.request_id)
    lanes_ = db.execute(select(Lane).where(Lane.unit_id == uid).order_by(Lane.name)).scalars().all()
    latest = {}
    for s in db.execute(select(LaneSurvey).where(LaneSurvey.lane_id.in_([ln.id for ln in lanes_]))
                        .order_by(LaneSurvey.captured_at)).scalars():
        latest[s.lane_id] = {"status": s.status, "data": s.data, "captured_at": ts(s.captured_at)}
    return {"id": u.id, "name": u.name, "status": u.status, "color": u.color, "request_id": r.id,
            "request_title": r.title, "notes": r.notes, "boundary": geojson(u.boundary), "center": point(r.center),
            "lanes": [{"id": ln.id, "name": ln.name, "highway": ln.highway, "length_m": round(ln.length_m),
                       "status": ln.status, "coords": [[y, x] for x, y in to_shape(ln.geom).coords],
                       "survey": latest.get(ln.id)} for ln in lanes_]}


class SurveyItem(BaseModel):
    client_id: str = Field(min_length=8, max_length=64)
    lane_id: int
    status: str = Field(pattern="^(done|skipped)$")
    data: dict = {}
    captured_at: datetime


class SyncIn(BaseModel):
    items: list[SurveyItem] = Field(max_length=500)


def _clean(data: dict, status: str):
    """Validate/normalise field input; reject impossible values rather than storing garbage."""
    out, errs = {}, []

    def num(k, lo, hi):
        v = data.get(k)
        if v in (None, ""):
            return
        try:
            v = int(float(v))
        except (TypeError, ValueError):
            errs.append(f"{k} must be a number")
            return
        if not lo <= v <= hi:
            errs.append(f"{k} must be between {lo} and {hi}")
            return
        out[k] = v

    if status == "skipped":
        out["skip_reason"] = data.get("skip_reason") or "other"
        out["notes"] = (data.get("notes") or "")[:500]
        return out, errs
    num("households", 0, 3000)
    num("apartment_units", 0, 3000)
    num("affluence", 1, 5)
    num("kirana_count", 0, 100)
    for k, allowed in {"building_mix": {"independent", "apartments", "mixed", "commercial", "vacant"},
                       "footfall": {"low", "medium", "high"},
                       "lane_condition": {"good", "narrow", "unpaved", "flood_prone"},
                       "vehicle_access": {"car", "two_wheeler", "walk_only"}}.items():
        v = data.get(k)
        if v:
            if v not in allowed:
                errs.append(f"{k} invalid")
            else:
                out[k] = v
    out["under_construction"] = bool(data.get("under_construction"))
    out["organised_store_name"] = (data.get("organised_store_name") or "")[:80] or None
    out["notes"] = (data.get("notes") or "")[:500] or None
    if "households" not in out:
        errs.append("households is required")
    return out, errs


@router.post("/field/sync")
def sync(body: SyncIn, me: User = Depends(require(SURVEY_EXEC)), db: Session = Depends(get_db)):
    """Idempotent batch upload from the (possibly offline) field app. Each item carries a
    client-generated id, so retries after a dropped connection never create duplicates."""
    results, touched = [], set()
    for it in body.items:
        if db.scalar(select(LaneSurvey.id).where(LaneSurvey.client_id == it.client_id)):
            results.append({"client_id": it.client_id, "ok": True, "duplicate": True})
            continue
        ln = db.get(Lane, it.lane_id)
        unit = db.get(WorkUnit, ln.unit_id) if ln and ln.unit_id else None
        if not ln or not unit or unit.assigned_to != me.id:
            results.append({"client_id": it.client_id, "ok": False, "error": "Lane not in your assigned units"})
            continue
        data, errs = _clean(it.data, it.status)
        if errs:
            results.append({"client_id": it.client_id, "ok": False, "error": "; ".join(errs)})
            continue
        cap = it.captured_at if it.captured_at.tzinfo else it.captured_at.replace(tzinfo=timezone.utc)
        try:
            with db.begin_nested():  # savepoint: a racing duplicate doesn't undo the rest of the batch
                db.add(LaneSurvey(client_id=it.client_id, lane_id=ln.id, osm_id=ln.osm_id, h3_9=ln.h3_9,
                                  surveyor_id=me.id, status=it.status, data=data, captured_at=min(cap, utcnow())))
                ln.status = it.status
        except IntegrityError:
            results.append({"client_id": it.client_id, "ok": True, "duplicate": True})
            continue
        touched.add(ln.request_id)
        results.append({"client_id": it.client_id, "ok": True})
    db.commit()
    for rid in touched:
        survey.refresh_progress(db, db.get(CatchmentRequest, rid))
    return {"results": results}
