"""Data model. All geometries are EPSG:4326 (WGS84 lon/lat); distance/area maths is done
in PostGIS on the geography type so results are in metres."""

from datetime import datetime, timezone

from geoalchemy2 import Geometry
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    BigInteger,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


Ts = DateTime(timezone=True)


# --------------------------------------------------------------------------- people
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(32), index=True)  # bd_manager|bd_exec|survey_manager|survey_exec
    phone: Mapped[str | None] = mapped_column(String(20))


# --------------------------------------------------------------------- public data
class OsmFetch(Base):
    """Log of Overpass downloads. Before downloading a bbox we check (ST_Covers) whether a
    fresh earlier download already covers it: a spatial cache."""

    __tablename__ = "osm_fetch"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    bbox = mapped_column(Geometry("POLYGON", srid=4326))
    source: Mapped[str] = mapped_column(String(20))  # overpass | synthetic
    endpoint: Mapped[str | None] = mapped_column(String(200))
    element_count: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class OsmPoi(Base):
    __tablename__ = "osm_poi"
    osm_key: Mapped[str] = mapped_column(String(32), primary_key=True)  # e.g. n123 / w456
    category: Mapped[str] = mapped_column(String(32), index=True)
    subcategory: Mapped[str | None] = mapped_column(String(48))
    name: Mapped[str | None] = mapped_column(String(200))
    brand: Mapped[str | None] = mapped_column(String(120))
    tags: Mapped[dict] = mapped_column(JSONB, default=dict)
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=True))
    h3_9: Mapped[str] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(20), default="osm")
    fetched_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class OsmRoad(Base):
    __tablename__ = "osm_road"
    osm_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    road_class: Mapped[str] = mapped_column(String(16), index=True)  # major|connector|lane
    highway: Mapped[str] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(String(200))
    geom = mapped_column(Geometry("LINESTRING", srid=4326, spatial_index=True))
    length_m: Mapped[float] = mapped_column(Float)
    h3_9: Mapped[str] = mapped_column(String(16), index=True)  # cell of the midpoint
    source: Mapped[str] = mapped_column(String(20), default="osm")
    fetched_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class SavomartStore(Base):
    __tablename__ = "savomart_store"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(Text)
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=True))
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    source: Mapped[str] = mapped_column(String(20), default="api")
    fetched_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class CensusWard(Base):
    """Optional: loaded by scripts/ingest_census_wards.py from a ward GeoJSON + Census figures."""

    __tablename__ = "census_ward"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    population: Mapped[int | None] = mapped_column(Integer)
    households: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(200))
    geom = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=True))


class PincodeBoundary(Base):
    """Optional: loaded by scripts/ingest_pincodes.py from the OGD all-India pincode GeoJSON."""

    __tablename__ = "pincode_boundary"
    pincode: Mapped[str] = mapped_column(String(6), primary_key=True)
    office_name: Mapped[str | None] = mapped_column(String(120))
    geom = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=True))


class ExternalCache(Base):
    __tablename__ = "external_cache"
    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


# ------------------------------------------------------------------------ M1 areas
class AreaReport(Base):
    __tablename__ = "area_report"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    selection_type: Mapped[str] = mapped_column(String(16))  # pincode|locality|cells
    selection_value: Mapped[str | None] = mapped_column(String(200))
    cells: Mapped[list] = mapped_column(JSONB, default=list)  # H3 res-8 cells
    boundary = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=True))
    center = mapped_column(Geometry("POINT", srid=4326))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    stage: Mapped[str | None] = mapped_column(String(80))
    progress: Mapped[int] = mapped_column(Integer, default=0)
    stage_log: Mapped[list] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(Float)
    grade: Mapped[str | None] = mapped_column(String(32))
    features: Mapped[dict] = mapped_column(JSONB, default=dict)
    breakdown: Mapped[list] = mapped_column(JSONB, default=list)
    hotspots: Mapped[list] = mapped_column(JSONB, default=list)
    cell_scores: Mapped[dict] = mapped_column(JSONB, default=dict)
    narrative: Mapped[str | None] = mapped_column(Text)
    narrative_source: Mapped[str | None] = mapped_column(String(40))
    narrative_check: Mapped[dict] = mapped_column(JSONB, default=dict)
    data_sources: Mapped[list] = mapped_column(JSONB, default=list)
    rerun_of: Mapped[int | None] = mapped_column(ForeignKey("area_report.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(Ts)


# --------------------------------------------------------------------- M2 property
class ScoutTask(Base):
    __tablename__ = "scout_task"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    report_id: Mapped[int | None] = mapped_column(ForeignKey("area_report.id"))
    hotspot_cell: Mapped[str | None] = mapped_column(String(16))
    center = mapped_column(Geometry("POINT", srid=4326))
    radius_m: Mapped[int] = mapped_column(Integer, default=400)
    brief: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|in_progress|done|cancelled
    due_date: Mapped[str | None] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class Property(Base):
    __tablename__ = "property"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    title: Mapped[str] = mapped_column(String(160))
    location = mapped_column(Geometry("POINT", srid=4326, spatial_index=True))
    device_location = mapped_column(Geometry("POINT", srid=4326))  # where the phone was
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float)
    address: Mapped[str | None] = mapped_column(Text)
    locality: Mapped[str | None] = mapped_column(String(120))
    pincode: Mapped[str | None] = mapped_column(String(6))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)  # commercial + physical fields
    quality_flags: Mapped[list] = mapped_column(JSONB, default=list)
    stage: Mapped[str] = mapped_column(String(24), default="NEW", index=True)
    eval_status: Mapped[str] = mapped_column(String(16), default="queued")
    latest_score: Mapped[float | None] = mapped_column(Float)
    latest_recommendation: Mapped[str | None] = mapped_column(String(16))
    duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("property.id"))
    scout_task_id: Mapped[int | None] = mapped_column(ForeignKey("scout_task.id"))
    report_id: Mapped[int | None] = mapped_column(ForeignKey("area_report.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(Ts, default=utcnow, onupdate=utcnow)

    events = relationship("PropertyEvent", order_by="PropertyEvent.id", lazy="selectin")


class PropertyPhoto(Base):
    __tablename__ = "property_photo"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id"), index=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    mime: Mapped[str] = mapped_column(String(40))
    caption: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class PropertyEvaluation(Base):
    __tablename__ = "property_evaluation"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    trigger: Mapped[str] = mapped_column(String(40))
    score: Mapped[float] = mapped_column(Float)
    recommendation: Mapped[str] = mapped_column(String(16))  # PROCEED|REVIEW|REJECT
    breakdown: Mapped[list] = mapped_column(JSONB, default=list)
    insights: Mapped[list] = mapped_column(JSONB, default=list)
    risks: Mapped[list] = mapped_column(JSONB, default=list)
    features: Mapped[dict] = mapped_column(JSONB, default=dict)
    narrative: Mapped[str | None] = mapped_column(Text)
    narrative_source: Mapped[str | None] = mapped_column(String(40))
    narrative_check: Mapped[dict] = mapped_column(JSONB, default=dict)
    catchment_id: Mapped[int | None] = mapped_column(ForeignKey("catchment_request.id"))
    data_sources: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


class PropertyEvent(Base):
    __tablename__ = "property_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("property.id"), index=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(40))
    from_stage: Mapped[str | None] = mapped_column(String(24))
    to_stage: Mapped[str | None] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


# ------------------------------------------------------------------- M3 catchment
class CatchmentRequest(Base):
    __tablename__ = "catchment_request"
    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(16))  # property|area
    property_id: Mapped[int | None] = mapped_column(ForeignKey("property.id"))
    report_id: Mapped[int | None] = mapped_column(ForeignKey("area_report.id"))
    title: Mapped[str] = mapped_column(String(160))
    center = mapped_column(Geometry("POINT", srid=4326))
    radius_m: Mapped[int | None] = mapped_column(Integer)
    cells: Mapped[list] = mapped_column(JSONB, default=list)  # H3 res-9 cells in scope
    survey_cells: Mapped[list] = mapped_column(JSONB, default=list)  # cells that need fresh survey
    reused_cells: Mapped[list] = mapped_column(JSONB, default=list)
    reuse_info: Mapped[dict] = mapped_column(JSONB, default=dict)
    boundary = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=True))
    # preparing -> requested -> planned -> in_progress -> completed  (or reused / failed / cancelled)
    status: Mapped[str] = mapped_column(String(16), default="preparing", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(8), default="normal")
    due_date: Mapped[str | None] = mapped_column(String(10))
    insights: Mapped[dict] = mapped_column(JSONB, default=dict)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(Ts)


class WorkUnit(Base):
    __tablename__ = "work_unit"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("catchment_request.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    cells: Mapped[list] = mapped_column(JSONB, default=list)
    boundary = mapped_column(Geometry("MULTIPOLYGON", srid=4326))
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="unassigned")
    lane_count: Mapped[int] = mapped_column(Integer, default=0)
    length_m: Mapped[float] = mapped_column(Float, default=0)
    color: Mapped[str] = mapped_column(String(10), default="#782B90")


class Lane(Base):
    __tablename__ = "lane"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("catchment_request.id"), index=True)
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("work_unit.id"), index=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    highway: Mapped[str] = mapped_column(String(32))
    geom = mapped_column(Geometry("LINESTRING", srid=4326, spatial_index=True))
    length_m: Mapped[float] = mapped_column(Float)
    h3_9: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending|done|skipped


class LaneSurvey(Base):
    __tablename__ = "lane_survey"
    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)  # idempotent offline sync
    lane_id: Mapped[int] = mapped_column(ForeignKey("lane.id"), index=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, index=True)
    h3_9: Mapped[str] = mapped_column(String(16), index=True)
    surveyor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(12))  # done|skipped
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    captured_at: Mapped[datetime] = mapped_column(Ts)
    synced_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)


Index("ix_lane_survey_cell_time", LaneSurvey.h3_9, LaneSurvey.captured_at)


class Activity(Base):
    """Lightweight activity feed so each persona sees what needs attention."""

    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    target_role: Mapped[str | None] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(200))
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(Ts, default=utcnow)
