import h3
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import BD_EXEC, BD_MANAGER, current_user, require
from ..db import get_db
from ..models import (Activity, AreaReport, CatchmentRequest, Property, PropertyEvaluation, PropertyEvent,
                      PropertyPhoto, ScoutTask, User)
from ..serial import point, ts
from ..services import geo, jobs
from ..services.property_eval import mock_rent_benchmark, run_property_evaluation

router = APIRouter(prefix="/api")

# ------------------------------------------------------------------ pipeline design
STAGES = ["NEW", "SHORTLISTED", "SITE_VISIT", "CATCHMENT_STUDY", "NEGOTIATION", "APPROVED", "ON_HOLD", "REJECTED"]
STAGE_LABELS = {
    "NEW": "New (auto-evaluated)", "SHORTLISTED": "Shortlisted", "SITE_VISIT": "Site visit & owner docs",
    "CATCHMENT_STUDY": "Catchment study", "NEGOTIATION": "Negotiation", "APPROVED": "Approved",
    "ON_HOLD": "On hold", "REJECTED": "Rejected",
}
TRANSITIONS = {
    "NEW": ["SHORTLISTED", "ON_HOLD", "REJECTED"],
    "SHORTLISTED": ["SITE_VISIT", "CATCHMENT_STUDY", "ON_HOLD", "REJECTED"],
    "SITE_VISIT": ["CATCHMENT_STUDY", "NEGOTIATION", "ON_HOLD", "REJECTED"],
    "CATCHMENT_STUDY": ["NEGOTIATION", "ON_HOLD", "REJECTED"],
    "NEGOTIATION": ["APPROVED", "ON_HOLD", "REJECTED"],
    "ON_HOLD": ["SHORTLISTED", "REJECTED"],
    "REJECTED": ["SHORTLISTED"],
    "APPROVED": [],
}
NOTE_REQUIRED = {"REJECTED", "ON_HOLD"}
DUPLICATE_RADIUS_M = 60


# ------------------------------------------------------------------ scout tasks
class ScoutTaskIn(BaseModel):
    title: str = Field(max_length=160)
    report_id: int | None = None
    hotspot_cell: str | None = None
    lat: float | None = None
    lon: float | None = None
    radius_m: int = Field(default=400, ge=100, le=3000)
    brief: str | None = None
    assigned_to: int
    due_date: str | None = None


def task_out(t: ScoutTask, db):
    n = db.scalar(select(func.count()).select_from(Property).where(Property.scout_task_id == t.id))
    return {"id": t.id, "title": t.title, "report_id": t.report_id, "hotspot_cell": t.hotspot_cell,
            "center": point(t.center), "radius_m": t.radius_m, "brief": t.brief, "assigned_to": t.assigned_to,
            "assignee": db.get(User, t.assigned_to).name if t.assigned_to else None, "status": t.status,
            "due_date": t.due_date, "created_at": ts(t.created_at), "properties": n}


@router.post("/scout-tasks")
def create_task(body: ScoutTaskIn, user: User = Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    if body.hotspot_cell:
        lat, lon = h3.cell_to_latlng(body.hotspot_cell)
    elif body.lat is not None and body.lon is not None:
        lat, lon = body.lat, body.lon
    else:
        raise HTTPException(422, "Give a hotspot cell or a lat/lon")
    exec_ = db.get(User, body.assigned_to)
    if not exec_ or exec_.role != BD_EXEC:
        raise HTTPException(422, "Assign to a BD executive")
    t = ScoutTask(title=body.title, report_id=body.report_id, hotspot_cell=body.hotspot_cell,
                  center=geo.point_wkt(lat, lon), radius_m=body.radius_m, brief=body.brief,
                  assigned_to=body.assigned_to, created_by=user.id, due_date=body.due_date)
    db.add(t)
    db.flush()
    db.add(Activity(actor_id=user.id, target_user_id=body.assigned_to, kind="scout_task",
                    message=f"{user.name} asked you to scout: {body.title}", link="/exec/tasks"))
    db.commit()
    return task_out(t, db)


@router.get("/scout-tasks")
def list_tasks(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(ScoutTask).order_by(ScoutTask.id.desc())
    if user.role == BD_EXEC:
        q = q.where(ScoutTask.assigned_to == user.id)
    return [task_out(t, db) for t in db.execute(q).scalars()]


class TaskStatusIn(BaseModel):
    status: str = Field(pattern="^(open|in_progress|done|cancelled)$")


@router.patch("/scout-tasks/{tid}")
def update_task(tid: int, body: TaskStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = db.get(ScoutTask, tid)
    if not t:
        raise HTTPException(404)
    if user.role == BD_EXEC and t.assigned_to != user.id or user.role not in (BD_EXEC, BD_MANAGER):
        raise HTTPException(403, "Not your task")
    t.status = body.status
    db.commit()
    return task_out(t, db)


# ------------------------------------------------------------------ properties
class PropertyIn(BaseModel):
    title: str = Field(min_length=3, max_length=160)
    lat: float
    lon: float
    device_lat: float | None = None
    device_lon: float | None = None
    gps_accuracy_m: float | None = None
    address: str | None = None
    locality: str | None = None
    pincode: str | None = Field(default=None, pattern=r"^\d{6}$|^$")
    scout_task_id: int | None = None
    rent_monthly: float | None = Field(default=None, ge=0)
    deposit_months: float | None = Field(default=None, ge=0, le=36)
    carpet_sqft: float | None = Field(default=None, ge=0, le=100000)
    frontage_ft: float | None = Field(default=None, ge=0, le=1000)
    floor: str | None = Field(default=None, pattern="^(ground|ground_plus_first|first|basement|other)$")
    ceiling_ft: float | None = Field(default=None, ge=0, le=60)
    parking_slots: int | None = Field(default=None, ge=0, le=500)
    power_kva: float | None = Field(default=None, ge=0, le=2000)
    property_type: str | None = None  # standalone|complex_unit|mall|residential_conversion
    availability: str | None = None  # immediate|1_3_months|3_plus_months
    owner_name: str | None = None
    owner_phone: str | None = None
    notes: str | None = None
    confirm_not_duplicate: bool = False


DETAIL_FIELDS = ["rent_monthly", "deposit_months", "carpet_sqft", "frontage_ft", "floor", "ceiling_ft",
                 "parking_slots", "power_kva", "property_type", "availability", "owner_name", "owner_phone", "notes"]


def nearby_properties(db, lat, lon, radius_m, exclude=None):
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    q = (select(Property, func.ST_Distance(func.Geography(Property.location), func.Geography(pt)).label("d"))
         .where(func.ST_DWithin(func.Geography(Property.location), func.Geography(pt), radius_m)).order_by("d"))
    if exclude:
        q = q.where(Property.id != exclude)
    return [{"id": p.id, "code": p.code, "title": p.title, "stage": p.stage, "distance_m": round(d)}
            for p, d in db.execute(q).all()]


def quality_flags(body: PropertyIn, db) -> list:
    flags = []
    if body.device_lat is not None and body.device_lon is not None:
        d = geo.haversine_m(body.lat, body.lon, body.device_lat, body.device_lon)
        if d > 150:
            flags.append({"code": "pin_far_from_device", "severity": "high" if d > 500 else "medium",
                          "message": f"Pin is {round(d)} m from where the phone was when submitted. Check it."})
    if body.gps_accuracy_m and body.gps_accuracy_m > 50:
        flags.append({"code": "gps_poor", "severity": "medium",
                      "message": f"GPS accuracy was ±{round(body.gps_accuracy_m)} m."})
    if body.rent_monthly is None:
        flags.append({"code": "rent_missing", "severity": "medium", "message": "Rent not captured."})
    if body.rent_monthly and body.carpet_sqft:
        psf = body.rent_monthly / body.carpet_sqft
        bench, _ = mock_rent_benchmark(body.lat, body.lon)
        if psf < 10 or psf > 600:
            flags.append({"code": "rent_implausible", "severity": "high",
                          "message": f"Rent works out to ₹{psf:.0f}/sq ft/month: likely a typo "
                                     f"(e.g. annual vs monthly, or lakhs vs rupees)."})
        elif psf > bench * 2.5 or psf < bench * 0.25:
            flags.append({"code": "rent_outlier", "severity": "medium",
                          "message": f"Rent ₹{psf:.0f}/sq ft is far from the mock benchmark ₹{bench}."})
    if body.carpet_sqft is None:
        flags.append({"code": "area_missing", "severity": "medium", "message": "Carpet area not captured."})
    if body.owner_phone and not body.owner_phone.replace("+", "").replace(" ", "").isdigit():
        flags.append({"code": "phone_format", "severity": "low", "message": "Owner phone doesn't look like a number."})
    return flags


def prop_summary(p: Property, db):
    photo = db.scalar(select(PropertyPhoto.id).where(PropertyPhoto.property_id == p.id).order_by(PropertyPhoto.id).limit(1))
    return {"id": p.id, "code": p.code, "title": p.title, "stage": p.stage, "stage_label": STAGE_LABELS[p.stage],
            "location": point(p.location), "locality": p.locality, "pincode": p.pincode, "address": p.address,
            "score": p.latest_score, "recommendation": p.latest_recommendation, "eval_status": p.eval_status,
            "rent_monthly": (p.details or {}).get("rent_monthly"), "carpet_sqft": (p.details or {}).get("carpet_sqft"),
            "flags": p.quality_flags, "duplicate_of": p.duplicate_of, "created_by": p.created_by,
            "created_by_name": db.get(User, p.created_by).name, "created_at": ts(p.created_at),
            "updated_at": ts(p.updated_at), "cover_photo": photo, "scout_task_id": p.scout_task_id,
            "report_id": p.report_id}


@router.get("/properties/meta")
def meta():
    return {"stages": [{"key": s, "label": STAGE_LABELS[s]} for s in STAGES], "transitions": TRANSITIONS,
            "note_required": sorted(NOTE_REQUIRED)}


@router.get("/properties/check")
def check_location(lat: float, lon: float, db: Session = Depends(get_db), _=Depends(current_user)):
    """Called by the onboarding form as soon as a pin is set: duplicates + area context + address."""
    if not geo.in_cma(lat, lon):
        return {"ok": False, "error": "This pin is outside the Chennai Metropolitan Area."}
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    area = db.execute(select(AreaReport.id, AreaReport.name, AreaReport.score, AreaReport.grade).where(
        AreaReport.status == "done", func.ST_Contains(AreaReport.boundary, pt)).order_by(AreaReport.id.desc()).limit(1)).first()
    return {"ok": True, "duplicates": nearby_properties(db, lat, lon, DUPLICATE_RADIUS_M),
            "area": dict(area._mapping) if area else None, "address": geo.reverse_geocode(db, lat, lon),
            "rent_benchmark_mock": mock_rent_benchmark(lat, lon)[0]}


@router.post("/properties")
def create_property(body: PropertyIn, user: User = Depends(require(BD_EXEC, BD_MANAGER)), db: Session = Depends(get_db)):
    if not geo.in_cma(body.lat, body.lon):
        raise HTTPException(422, "Pin is outside the Chennai Metropolitan Area. Move the pin to the property.")
    dupes = nearby_properties(db, body.lat, body.lon, DUPLICATE_RADIUS_M)
    if dupes and not body.confirm_not_duplicate:
        raise HTTPException(409, {"message": "Possible duplicate: a property is already onboarded within "
                                             f"{DUPLICATE_RADIUS_M} m.", "duplicates": dupes})
    flags = quality_flags(body, db)
    if dupes:
        flags.append({"code": "possible_duplicate", "severity": "medium",
                      "message": f"Onboarded {dupes[0]['distance_m']} m from {dupes[0]['code']}; executive confirmed it's a different unit."})
    n = (db.scalar(select(func.max(Property.id))) or 0) + 1
    details = {k: getattr(body, k) for k in DETAIL_FIELDS}
    p = Property(code=f"PR-{n:04d}", title=body.title, location=geo.point_wkt(body.lat, body.lon),
                 device_location=geo.point_wkt(body.device_lat, body.device_lon) if body.device_lat is not None else None,
                 gps_accuracy_m=body.gps_accuracy_m, address=body.address, locality=body.locality,
                 pincode=body.pincode or None, details=details, quality_flags=flags, created_by=user.id,
                 scout_task_id=body.scout_task_id, duplicate_of=dupes[0]["id"] if dupes else None)
    db.add(p)
    db.flush()
    db.add(PropertyEvent(property_id=p.id, actor_id=user.id, action="onboarded", to_stage="NEW",
                         note=f"Onboarded with {len(flags)} data-quality flag(s)" if flags else "Onboarded"))
    if body.scout_task_id:
        t = db.get(ScoutTask, body.scout_task_id)
        if t and t.status == "open":
            t.status = "in_progress"
    db.add(Activity(actor_id=user.id, target_role=BD_MANAGER, kind="property_new",
                    message=f"{user.name} onboarded {p.code} {p.title}", link=f"/properties/{p.id}"))
    db.commit()
    jobs.submit(run_property_evaluation, p.id, "onboard")
    return prop_summary(p, db)


@router.post("/properties/{pid}/photos")
async def upload_photo(pid: int, file: UploadFile = File(...), caption: str = Form(default=""),
                       user: User = Depends(require(BD_EXEC, BD_MANAGER)), db: Session = Depends(get_db)):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(415, "Only images")
    data = await file.read()
    if len(data) > 3_000_000:
        raise HTTPException(413, "Photo too large (max 3 MB; the app compresses before upload)")
    ph = PropertyPhoto(property_id=pid, content=data, mime=file.content_type, caption=caption[:120] or None)
    db.add(ph)
    db.commit()
    return {"id": ph.id}


@router.get("/photos/{photo_id}")
def get_photo(photo_id: int, db: Session = Depends(get_db)):
    ph = db.get(PropertyPhoto, photo_id)
    if not ph:
        raise HTTPException(404)
    return Response(ph.content, media_type=ph.mime, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/properties")
def list_properties(mine: bool = False, stage: str | None = None, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    q = select(Property).order_by(Property.updated_at.desc())
    if mine or user.role == BD_EXEC:
        q = q.where(Property.created_by == user.id)
    if stage:
        q = q.where(Property.stage == stage)
    return [prop_summary(p, db) for p in db.execute(q).scalars()]


@router.get("/properties/{pid}")
def property_detail(pid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    evals = db.execute(select(PropertyEvaluation).where(PropertyEvaluation.property_id == pid)
                       .order_by(PropertyEvaluation.version.desc())).scalars().all()
    photos = db.execute(select(PropertyPhoto.id, PropertyPhoto.caption).where(PropertyPhoto.property_id == pid)).all()
    catch = db.execute(select(CatchmentRequest).where(CatchmentRequest.property_id == pid)
                       .order_by(CatchmentRequest.id.desc())).scalars().all()
    users = {u.id: u.name for u in db.execute(select(User)).scalars()}
    return {
        **prop_summary(p, db), "details": p.details, "device_location": point(p.device_location),
        "gps_accuracy_m": p.gps_accuracy_m,
        "allowed_transitions": TRANSITIONS[p.stage] if user.role == BD_MANAGER else [],
        "photos": [{"id": i, "caption": c} for i, c in photos],
        "evaluations": [{"id": e.id, "version": e.version, "trigger": e.trigger, "score": e.score,
                         "recommendation": e.recommendation, "breakdown": e.breakdown, "insights": e.insights,
                         "risks": e.risks, "features": e.features, "narrative": e.narrative,
                         "narrative_source": e.narrative_source, "narrative_check": e.narrative_check,
                         "catchment_id": e.catchment_id, "data_sources": e.data_sources,
                         "created_at": ts(e.created_at)} for e in evals],
        "events": [{"id": e.id, "action": e.action, "from": e.from_stage, "to": e.to_stage, "note": e.note,
                    "actor": users.get(e.actor_id, "System"), "at": ts(e.created_at)} for e in p.events],
        "catchments": [{"id": c.id, "status": c.status, "title": c.title, "created_at": ts(c.created_at),
                        "insights": c.insights} for c in catch],
        "nearby": nearby_properties(db, point(p.location)["lat"], point(p.location)["lon"], 300, exclude=p.id),
    }


class PatchIn(BaseModel):
    title: str | None = None
    lat: float | None = None
    lon: float | None = None
    details: dict | None = None
    note: str | None = None


@router.patch("/properties/{pid}")
def patch_property(pid: int, body: PatchIn, user: User = Depends(require(BD_EXEC, BD_MANAGER)), db: Session = Depends(get_db)):
    """Fix bad field input (wrong pin, missing rent...). Logged, and triggers re-evaluation."""
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    if user.role == BD_EXEC and p.created_by != user.id:
        raise HTTPException(403, "You can only edit properties you onboarded")
    changed = []
    if body.title:
        p.title = body.title
        changed.append("title")
    if body.lat is not None and body.lon is not None:
        if not geo.in_cma(body.lat, body.lon):
            raise HTTPException(422, "Pin is outside Chennai")
        p.location = geo.point_wkt(body.lat, body.lon)
        p.quality_flags = [f for f in p.quality_flags if f["code"] not in ("pin_far_from_device", "gps_poor")]
        changed.append("location")
    if body.details:
        d = dict(p.details)
        for k, v in body.details.items():
            if k in DETAIL_FIELDS:
                d[k] = v
                changed.append(k)
        p.details = d
        codes = {"rent_monthly": "rent_missing", "carpet_sqft": "area_missing"}
        p.quality_flags = [f for f in p.quality_flags
                           if not any(f["code"] == codes.get(k) and d.get(k) is not None for k in codes)
                           and f["code"] not in ("rent_implausible", "rent_outlier")]
    if not changed:
        raise HTTPException(422, "Nothing to update")
    db.add(PropertyEvent(property_id=pid, actor_id=user.id, action="updated",
                         note=f"Updated {', '.join(sorted(set(changed)))}" + (f": {body.note}" if body.note else "")))
    db.commit()
    jobs.submit(run_property_evaluation, pid, "data updated")
    return prop_summary(p, db)


class TransitionIn(BaseModel):
    to_stage: str
    note: str | None = None


@router.post("/properties/{pid}/transition")
def transition(pid: int, body: TransitionIn, user: User = Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    if body.to_stage not in TRANSITIONS.get(p.stage, []):
        raise HTTPException(409, f"Can't move from {p.stage} to {body.to_stage}")
    if (body.to_stage in NOTE_REQUIRED or p.stage == "REJECTED") and not (body.note or "").strip():
        raise HTTPException(422, "A reason is required for this move")
    prev = p.stage
    p.stage = body.to_stage
    db.add(PropertyEvent(property_id=pid, actor_id=user.id, action="stage_change", from_stage=prev,
                         to_stage=body.to_stage, note=body.note))
    msg = {"SITE_VISIT": "please proceed with a site visit & owner documents",
           "SHORTLISTED": "shortlisted", "REJECTED": "rejected", "ON_HOLD": "put on hold",
           "NEGOTIATION": "moved to negotiation", "APPROVED": "approved 🎉", "CATCHMENT_STUDY": "sent for catchment study"}
    db.add(Activity(actor_id=user.id, target_user_id=p.created_by, kind="stage_change",
                    message=f"{p.code} {p.title}: {msg.get(body.to_stage, body.to_stage)}"
                            + (f" ({body.note})" if body.note else ""), link=f"/properties/{p.id}"))
    db.commit()
    return prop_summary(p, db)


class CommentIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


@router.post("/properties/{pid}/comment")
def comment(pid: int, body: CommentIn, user: User = Depends(require(BD_EXEC, BD_MANAGER)), db: Session = Depends(get_db)):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    db.add(PropertyEvent(property_id=pid, actor_id=user.id, action="comment", note=body.note))
    target = p.created_by if user.role == BD_MANAGER else None
    db.add(Activity(actor_id=user.id, target_user_id=target, target_role=None if target else BD_MANAGER,
                    kind="comment", message=f"{user.name} on {p.code}: {body.note[:120]}", link=f"/properties/{p.id}"))
    db.commit()
    return {"ok": True}


@router.post("/properties/{pid}/reevaluate")
def reevaluate(pid: int, _=Depends(require(BD_MANAGER)), db: Session = Depends(get_db)):
    p = db.get(Property, pid)
    if not p:
        raise HTTPException(404)
    p.eval_status = "queued"
    db.commit()
    jobs.submit(run_property_evaluation, pid, "manual")
    return {"ok": True}

