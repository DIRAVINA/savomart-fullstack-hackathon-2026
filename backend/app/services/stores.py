"""Savomart operational stores from the internal Bridge API, cached in PostGIS.

The response schema isn't documented, so parsing is defensive: we walk the JSON for
objects that carry a latitude/longitude pair (flat or nested under location/address)."""

from datetime import timedelta

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ExternalCache, SavomartStore, utcnow
from .geo import in_cma

LAT_KEYS = ("latitude", "lat", "store_latitude", "store_lat", "geo_lat")
LON_KEYS = ("longitude", "lng", "lon", "long", "store_longitude", "store_lng", "store_long", "geo_lng")
NAME_KEYS = ("store_name", "name", "display_name", "title", "store_code", "code")
ID_KEYS = ("id", "store_id", "store_code", "code", "uuid")
ADDR_KEYS = ("address", "store_address", "full_address", "address_line1", "locality", "area")


def _num(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _find_coords(obj: dict):
    lat = next((_num(obj[k]) for k in LAT_KEYS if k in obj and _num(obj[k]) is not None), None)
    lon = next((_num(obj[k]) for k in LON_KEYS if k in obj and _num(obj[k]) is not None), None)
    if lat is not None and lon is not None:
        return lat, lon
    for k in ("location", "geo", "coordinates", "address", "store_location", "geo_location"):
        v = obj.get(k)
        if isinstance(v, dict):
            got = _find_coords(v)
            if got:
                return got
        if isinstance(v, list) and len(v) == 2 and all(_num(x) is not None for x in v):
            a, b = _num(v[0]), _num(v[1])
            return (a, b) if abs(a) < abs(b) else (b, a)  # India: lat (8-37) < lon (68-97)
    return None


def parse_stores(payload):
    out, seen = [], set()

    def walk(node):
        if isinstance(node, dict):
            coords = _find_coords(node)
            if coords:
                lat, lon = coords
                if 5 < lat < 38 and 65 < lon < 98:  # sanity: inside India
                    sid = next((str(node[k]) for k in ID_KEYS if node.get(k) not in (None, "")), f"{lat:.5f},{lon:.5f}")
                    if sid not in seen:
                        seen.add(sid)
                        name = next((str(node[k]) for k in NAME_KEYS if node.get(k)), f"Savomart {sid}")
                        addr = next((node[k] for k in ADDR_KEYS if isinstance(node.get(k), str)), None)
                        out.append({"id": sid[:64], "name": name[:200], "address": addr, "lat": lat, "lon": lon,
                                    "raw": {k: v for k, v in node.items() if isinstance(v, (str, int, float, bool))}})
                return
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(payload)
    return out


def _fetch_remote():
    s = get_settings()
    headers = {"X-cron-token": s.savomart_stores_token, "User-Agent": s.http_user_agent}
    last_err = None
    # The documented curl uses --data '' (i.e. POST); fall back to GET just in case.
    for method in ("POST", "GET"):
        try:
            r = httpx.request(method, s.savomart_stores_url, headers=headers,
                              content=b"" if method == "POST" else None, timeout=25, follow_redirects=True)
            if r.status_code == 200:
                return r.json()
            last_err = f"HTTP {r.status_code}"
        except (httpx.HTTPError, ValueError) as e:
            last_err = e.__class__.__name__
    raise RuntimeError(f"Stores API failed: {last_err}")


SYNTHETIC_STORES = [  # OFFLINE_DEMO only, clearly labelled
    {"id": "SYN-1", "name": "Synthetic Savomart A (offline demo)", "lat": 12.9815, "lon": 80.2180},
    {"id": "SYN-2", "name": "Synthetic Savomart B (offline demo)", "lat": 13.0850, "lon": 80.2101},
    {"id": "SYN-3", "name": "Synthetic Savomart C (offline demo)", "lat": 12.9249, "lon": 80.1000},
]


def refresh_stores(db: Session, force=False) -> dict:
    """Returns provenance: {status, source, fetched_at, count, error?}."""
    s = get_settings()
    meta = db.get(ExternalCache, "stores:meta")
    if meta and not force and utcnow() - meta.fetched_at < timedelta(hours=s.stores_ttl_hours):
        return meta.payload

    source, error, stores = "api", None, None
    if s.offline_demo:
        stores, source = [dict(x, address=None, raw={}) for x in SYNTHETIC_STORES], "synthetic"
    elif not s.savomart_stores_token:
        error = "SAVOMART_STORES_TOKEN not configured"
    else:
        try:
            stores = parse_stores(_fetch_remote())
            if not stores:
                error = "Stores API returned no recognisable coordinates"
        except Exception as e:  # network / auth / schema
            error = str(e)[:200]

    now = utcnow()
    if stores:
        db.execute(delete(SavomartStore))
        for st in stores:
            db.add(SavomartStore(id=st["id"], name=st["name"], address=st.get("address"),
                                 geom=f"SRID=4326;POINT({st['lon']} {st['lat']})", raw=st.get("raw", {}),
                                 source=source, fetched_at=now))
        payload = {"status": "ok", "source": source, "fetched_at": now.isoformat(), "count": len(stores),
                   "in_chennai": sum(1 for x in stores if in_cma(x["lat"], x["lon"]))}
    else:
        existing = db.scalar(select(func.count()).select_from(SavomartStore))
        last = db.scalar(select(func.max(SavomartStore.fetched_at)))
        payload = {"status": "stale" if existing else "unavailable", "source": "cache" if existing else None,
                   "fetched_at": last.isoformat() if last else None, "count": existing, "error": error}
    if meta:
        meta.payload, meta.fetched_at = payload, now
    else:
        db.add(ExternalCache(key="stores:meta", payload=payload, fetched_at=now))
    db.commit()
    return payload


def nearest_stores(db: Session, lat: float, lon: float, limit=3):
    pt = func.ST_SetSRID(func.ST_MakePoint(lon, lat), 4326)
    rows = db.execute(
        select(SavomartStore.id, SavomartStore.name, func.ST_Y(SavomartStore.geom), func.ST_X(SavomartStore.geom),
               func.ST_Distance(func.Geography(SavomartStore.geom), func.Geography(pt)).label("d"))
        .order_by(SavomartStore.geom.op("<->")(pt)).limit(limit)
    ).all()
    return [{"id": r[0], "name": r[1], "lat": r[2], "lon": r[3], "distance_m": round(r[4])} for r in rows]


def all_stores(db: Session):
    rows = db.execute(select(SavomartStore.id, SavomartStore.name, SavomartStore.address,
                             func.ST_Y(SavomartStore.geom), func.ST_X(SavomartStore.geom), SavomartStore.source)).all()
    return [{"id": r[0], "name": r[1], "address": r[2], "lat": r[3], "lon": r[4], "source": r[5]} for r in rows]
