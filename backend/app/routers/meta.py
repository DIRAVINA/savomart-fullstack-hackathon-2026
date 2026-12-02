from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..auth import current_user
from ..config import get_settings
from ..db import get_db
from ..models import Activity, AreaReport, CatchmentRequest, Property, ScoutTask, User, WorkUnit
from ..serial import ts
from ..services import geo, stores
from ..services.llm import llm_enabled

router = APIRouter(prefix="/api")


@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    s = get_settings()
    return {"ok": True, "llm": llm_enabled(), "llm_model": s.llm_model if llm_enabled() else None,
            "offline_demo": s.offline_demo, "stores_token": bool(s.savomart_stores_token)}


@router.get("/users")
def users(db: Session = Depends(get_db)):
    return [{"id": u.id, "name": u.name, "role": u.role} for u in db.execute(select(User).order_by(User.id)).scalars()]


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"id": user.id, "name": user.name, "role": user.role}


@router.get("/inbox")
def inbox(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Counts of what needs this persona's attention + recent activity."""
    c = {}
    if user.role == "bd_manager":
        c["properties_to_review"] = db.scalar(select(func.count()).select_from(Property).where(Property.stage == "NEW"))
        c["reports_running"] = db.scalar(select(func.count()).select_from(AreaReport).where(
            AreaReport.status.in_(["queued", "running"])))
        c["catchments_open"] = db.scalar(select(func.count()).select_from(CatchmentRequest).where(
            CatchmentRequest.status.in_(["preparing", "requested", "planned", "in_progress"])))
    elif user.role == "bd_exec":
        c["open_scout_tasks"] = db.scalar(select(func.count()).select_from(ScoutTask).where(
            ScoutTask.assigned_to == user.id, ScoutTask.status.in_(["open", "in_progress"])))
        c["my_properties"] = db.scalar(select(func.count()).select_from(Property).where(Property.created_by == user.id))
    elif user.role == "survey_manager":
        c["requests_to_plan"] = db.scalar(select(func.count()).select_from(CatchmentRequest).where(
            CatchmentRequest.status == "requested"))
        c["units_unassigned"] = db.scalar(select(func.count()).select_from(WorkUnit).where(WorkUnit.assigned_to.is_(None)))
    else:
        c["my_open_units"] = db.scalar(select(func.count()).select_from(WorkUnit).where(
            WorkUnit.assigned_to == user.id, WorkUnit.status != "done"))
    acts = db.execute(select(Activity).where(or_(Activity.target_user_id == user.id, Activity.target_role == user.role))
                      .order_by(Activity.id.desc()).limit(25)).scalars().all()
    unread = sum(1 for a in acts if not a.read)
    return {"counts": c, "unread": unread, "activity": [
        {"id": a.id, "kind": a.kind, "message": a.message, "link": a.link, "read": a.read, "at": ts(a.created_at)}
        for a in acts]}


@router.post("/inbox/read")
def mark_read(user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.execute(update(Activity).where(or_(Activity.target_user_id == user.id, Activity.target_role == user.role))
               .values(read=True))
    db.commit()
    return {"ok": True}


@router.get("/geo/search")
def geo_search(q: str = Query(min_length=2), db: Session = Depends(get_db), _=Depends(current_user)):
    try:
        return geo.search_places(db, q)
    except geo.GeoError as e:
        raise HTTPException(503, str(e))


@router.get("/geo/resolve")
def geo_resolve(type: str, value: str, db: Session = Depends(get_db), _=Depends(current_user)):
    try:
        r = geo.resolve_selection(db, type, value)
    except geo.GeoError as e:
        raise HTTPException(422, str(e))
    lat, lon = geo.cells_center(r["cells"])
    return {**r, "center": {"lat": lat, "lon": lon}}


@router.get("/geo/reverse")
def geo_reverse(lat: float, lon: float, db: Session = Depends(get_db), _=Depends(current_user)):
    return geo.reverse_geocode(db, lat, lon)


@router.get("/stores")
def list_stores(db: Session = Depends(get_db), _=Depends(current_user)):
    meta = stores.refresh_stores(db)
    return {"meta": meta, "stores": stores.all_stores(db)}
