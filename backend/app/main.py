import logging
from pathlib import Path

import h3
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, update

from .config import get_settings
from .db import SessionLocal, init_db
from .models import AreaReport, CatchmentRequest, Property, PropertyEvent, ScoutTask, User
from .routers import areas, catchments, meta, properties
from .services import geo, jobs
from .services.analysis import run_area_analysis
from .services.property_eval import run_property_evaluation

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Savo SiteScout API", version="1.0")
s = get_settings()
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.cors_origins.split(",")],
                   allow_methods=["*"], allow_headers=["*"])
for r in (meta.router, areas.router, properties.router, catchments.router):
    app.include_router(r)

DEMO_USERS = [
    ("Priya Raman", "bd_manager"), ("Arun Kumar", "bd_exec"), ("Karthik S", "bd_exec"),
    ("Meena Iyer", "survey_manager"), ("Ravi Shankar", "survey_exec"), ("Divya N", "survey_exec"),
]

# Demo seed: two areas analysed on real OSM data + three sample properties (clearly marked DEMO)
DEMO_AREAS = [("Velachery (demo seed)", 12.9791, 80.2209), ("Tambaram West (demo seed)", 12.9249, 80.1000)]
DEMO_PROPERTIES = [
    ("DEMO · Ground-floor unit near Vijayanagar bus stand", 12.9757, 80.2205,
     dict(rent_monthly=180000, carpet_sqft=2400, frontage_ft=32, floor="ground", parking_slots=4, power_kva=25,
          property_type="standalone", availability="1_3_months", deposit_months=10)),
    ("DEMO · First-floor showroom off Taramani Link Rd", 12.9842, 80.2262,
     dict(rent_monthly=95000, carpet_sqft=1800, frontage_ft=18, floor="first", parking_slots=1, power_kva=15,
          property_type="complex_unit", availability="immediate", deposit_months=6)),
    ("DEMO · Corner shop, residential lane", 12.9712, 80.2148,
     dict(rent_monthly=None, carpet_sqft=1500, frontage_ft=24, floor="ground", parking_slots=2,
          property_type="residential_conversion", availability="3_plus_months")),
]


def seed():
    db = SessionLocal()
    try:
        if db.scalar(select(User.id).limit(1)):
            return
        users = [User(name=n, role=r) for n, r in DEMO_USERS]
        db.add_all(users)
        db.commit()
        if not s.seed_demo:
            return
        mgr, ex = users[0], users[1]
        reports = []
        for name, lat, lon in DEMO_AREAS:
            cells = sorted(h3.grid_disk(h3.latlng_to_cell(lat, lon, geo.SELECT_RES), 2))
            c = geo.cells_center(cells)
            r = AreaReport(name=name, selection_type="cells", selection_value=name, cells=cells,
                           boundary=geo.cells_wkt(cells), center=geo.point_wkt(*c), created_by=mgr.id,
                           data_sources=[{"name": "Area selection", "detail": "Demo seed: 2-ring hex buffer", "fetched_at": None}])
            db.add(r)
            reports.append(r)
        db.commit()
        task = ScoutTask(title="Scout Velachery main-road frontage (demo)", report_id=reports[0].id,
                         center=geo.point_wkt(12.9757, 80.2205), radius_m=600, assigned_to=ex.id, created_by=mgr.id,
                         brief="Ground-floor units 1,500–4,000 sq ft with 20+ ft frontage.")
        db.add(task)
        db.commit()
        props = []
        for i, (title, lat, lon, d) in enumerate(DEMO_PROPERTIES, 1):
            flags = [] if d.get("rent_monthly") else [{"code": "rent_missing", "severity": "medium", "message": "Rent not captured."}]
            p = Property(code=f"PR-{i:04d}", title=title, location=geo.point_wkt(lat, lon), details=d,
                         quality_flags=flags, created_by=ex.id, scout_task_id=task.id, locality="Velachery")
            db.add(p)
            db.flush()
            db.add(PropertyEvent(property_id=p.id, actor_id=ex.id, action="onboarded", to_stage="NEW", note="Demo seed"))
            props.append(p)
        db.commit()
        # one sequential job: avoids hammering the public Overpass servers on first boot
        jobs.submit(_seed_jobs, [r.id for r in reports], [p.id for p in props])
    finally:
        db.close()


def _seed_jobs(report_ids, property_ids):
    for rid in report_ids:
        try:
            run_area_analysis(rid)
        except Exception:
            logging.exception("seed analysis %s failed", rid)
    for pid in property_ids:
        try:
            run_property_evaluation(pid, "onboard")
        except Exception:
            logging.exception("seed evaluation %s failed", pid)


def recover_interrupted():
    """Jobs don't survive a restart; flag them so the user sees a Retry button, not a forever-spinner."""
    db = SessionLocal()
    try:
        db.execute(update(AreaReport).where(AreaReport.status.in_(["queued", "running"])).values(
            status="failed", error="Interrupted by a server restart. Press Retry: cached data is reused."))
        db.execute(update(CatchmentRequest).where(CatchmentRequest.status == "preparing").values(
            status="failed", error="Interrupted by a server restart. Press Retry."))
        for p in db.execute(select(Property).where(Property.eval_status.in_(["queued", "running"]))).scalars():
            jobs.submit(run_property_evaluation, p.id, "resume after restart")
        db.commit()
    finally:
        db.close()


@app.on_event("startup")
def startup():
    init_db()
    recover_interrupted()
    seed()


@app.exception_handler(Exception)
async def unhandled(_, exc):
    logging.exception("Unhandled error")
    return JSONResponse({"detail": "Internal error: " + exc.__class__.__name__}, status_code=500)


# ---------------------------------------------------------------- serve the React build
dist = (Path(__file__).resolve().parent.parent / s.frontend_dist).resolve()
if dist.exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = dist / path
        if path and f.is_file() and dist in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(dist / "index.html")
