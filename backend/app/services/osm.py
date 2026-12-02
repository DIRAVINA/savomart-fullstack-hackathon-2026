"""OpenStreetMap ingestion via Overpass.

Raw Overpass elements are cleaned into two PostGIS tables:
  * osm_poi  - one row per shop/amenity/office/transit feature, with a Savomart-relevant
               `category` (organised_grocery, kirana, daily_needs, education, ...)
  * osm_road - one row per road way, classified major / connector / lane, with length.
Every download is logged in osm_fetch; a later request whose bbox is ST_Covered by a fresh
download is served from the database (spatial cache).
"""

import gc
import hashlib
import math
import random
import re
import time
from datetime import timedelta

import h3
import httpx
from shapely.geometry import LineString
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ExternalCache, OsmFetch, OsmPoi, OsmRoad, utcnow
from .geo import FINE_RES, bbox_wkt, haversine_m

ORGANISED_BRANDS = [
    "reliance", "smart point", "smart bazaar", "jiomart", "more", "dmart", "d-mart", "d mart",
    "nilgiris", "spencer", "star bazaar", "star market", "kannan departmental", "pazhamudir",
    "big bazaar", "spar", "nature's basket", "natures basket", "heritage fresh", "grace supermarket",
    "ratnadeep", "easyday", "vishal mega mart", "zudio", "lulu", "nuts n spices", "amma unavagam",
]
# keep "more" / "spar" from matching words like "Moretti" / "Sparkle"
_BRAND_RE = re.compile(r"\b(" + "|".join(re.escape(b) for b in ORGANISED_BRANDS) + r")\b", re.I)

LANE_HIGHWAYS = {"residential", "unclassified", "living_street"}
CONNECTOR_HIGHWAYS = {"tertiary", "tertiary_link"}
MAJOR_HIGHWAYS = {"trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link"}
SERVICE_EXCLUDE = {"parking_aisle", "driveway", "drive-through", "emergency_access"}

CATEGORY_LABELS = {
    "organised_grocery": "Organised grocery / supermarket",
    "kirana": "Kirana / convenience / grocery",
    "daily_needs": "Pharmacy, bakery, dairy, meat",
    "education": "Schools & colleges",
    "health": "Hospitals & clinics",
    "finance": "Banks & ATMs",
    "worship": "Places of worship",
    "food": "Restaurants & cafes",
    "office": "Offices",
    "transit": "Bus stops & stations",
    "retail_other": "Other shops",
    "savomart_osm": "Savomart (as mapped in OSM)",
    "place": "Named place with population",
}
ANCHOR_CATEGORIES = ("daily_needs", "education", "health", "finance", "worship", "office")


class OsmError(Exception):
    pass


# ------------------------------------------------------------------ classification
def classify_poi(tags: dict):
    """Return (category, subcategory) or None if irrelevant for grocery site selection."""
    name = (tags.get("name") or tags.get("name:en") or "").strip()
    brand = (tags.get("brand") or tags.get("brand:en") or "").strip()
    shop, amenity = tags.get("shop"), tags.get("amenity")
    label = f"{brand} {name}".lower()

    if "savomart" in label or "savo mart" in label:
        return "savomart_osm", shop or amenity
    if tags.get("place") and tags.get("population"):
        return "place", tags.get("place")
    if shop in ("supermarket", "department_store", "wholesale"):
        return "organised_grocery", shop
    if shop in ("convenience", "grocery", "general", "greengrocer", "variety_store", "frozen_food"):
        if brand or _BRAND_RE.search(name):
            return "organised_grocery", shop
        return "kirana", shop
    if shop in ("bakery", "dairy", "butcher", "seafood", "chemist", "confectionery", "beverages") \
            or amenity == "pharmacy":
        return "daily_needs", shop or amenity
    if amenity in ("school", "college", "university", "kindergarten"):
        return "education", amenity
    if amenity in ("hospital", "clinic", "doctors", "dentist"):
        return "health", amenity
    if amenity in ("bank", "atm"):
        return "finance", amenity
    if amenity == "place_of_worship":
        return "worship", tags.get("religion")
    if amenity in ("restaurant", "cafe", "fast_food", "food_court", "ice_cream"):
        return "food", amenity
    if tags.get("office") or amenity == "coworking_space":
        return "office", tags.get("office") or amenity
    if tags.get("highway") == "bus_stop" or tags.get("railway") in ("station", "halt") \
            or tags.get("public_transport") == "station" or amenity == "bus_station":
        return "transit", tags.get("railway") or tags.get("station") or "bus_stop"
    if shop:
        return "retail_other", shop
    return None


def classify_road(tags: dict):
    hw = tags.get("highway")
    if hw in MAJOR_HIGHWAYS:
        return "major"
    if hw in CONNECTOR_HIGHWAYS:
        return "connector"
    if hw in LANE_HIGHWAYS:
        return "lane"
    if hw == "service" and tags.get("service") not in SERVICE_EXCLUDE and tags.get("access") != "private":
        return "lane"
    return None


def line_length_m(coords):
    return sum(haversine_m(a[1], a[0], b[1], b[0]) for a, b in zip(coords, coords[1:]))


# ------------------------------------------------------------------ Overpass
def _overpass_query(bbox):
    s, w, n, e = bbox
    b = f"{s:.6f},{w:.6f},{n:.6f},{e:.6f}"
    return f"""[out:json][timeout:150][maxsize:268435456];
(
  nwr["shop"]({b});
  nwr["amenity"~"^(pharmacy|school|college|university|kindergarten|hospital|clinic|doctors|dentist|bank|atm|place_of_worship|restaurant|cafe|fast_food|food_court|ice_cream|coworking_space|bus_station)$"]({b});
  nwr["office"]({b});
  node["highway"="bus_stop"]({b});
  nwr["railway"~"^(station|halt)$"]({b});
  nwr["public_transport"="station"]({b});
  node["place"]["population"]({b});
);
out center tags;
way["highway"~"^(trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|residential|unclassified|living_street|service)$"]({b});
out geom tags;"""


def _post_overpass(query: str, timeout=180):
    s = get_settings()
    errors = []
    for url in [u.strip() for u in s.overpass_urls.split(",") if u.strip()]:
        for attempt in range(2):
            try:
                r = httpx.post(url, data={"data": query}, timeout=timeout,
                               headers={"User-Agent": s.http_user_agent})
                if r.status_code == 200:
                    return r.json(), url
                errors.append(f"{url.split('/')[2]}: HTTP {r.status_code}")
                if r.status_code in (429, 504) and attempt == 0:
                    time.sleep(8)  # rate-limited / busy: back off once, then try the next mirror
                    continue
            except (httpx.HTTPError, ValueError) as e:
                errors.append(f"{url.split('/')[2]}: {e.__class__.__name__}")
            break
    raise OsmError("All Overpass mirrors failed (" + "; ".join(errors) + ")")


def parse_elements(elements):
    pois, roads = [], []
    for el in elements:
        tags = el.get("tags") or {}
        if el.get("type") == "way" and "geometry" in el and tags.get("highway"):
            cls = classify_road(tags)
            if not cls:
                continue
            coords = [(p["lon"], p["lat"]) for p in el["geometry"] if p]
            if len(coords) < 2:
                continue
            length = line_length_m(coords)
            mid = LineString(coords).interpolate(0.5, normalized=True)
            roads.append({
                "osm_id": el["id"], "road_class": cls, "highway": tags["highway"],
                "name": (tags.get("name") or "")[:200] or None,
                "geom": "SRID=4326;" + LineString(coords).wkt, "length_m": round(length, 1),
                "h3_9": h3.latlng_to_cell(mid.y, mid.x, FINE_RES),
            })
            continue
        if el.get("type") == "node":
            lat, lon = el.get("lat"), el.get("lon")
        else:
            c = el.get("center") or {}
            lat, lon = c.get("lat"), c.get("lon")
        if lat is None or lon is None:
            continue
        cl = classify_poi(tags)
        if not cl:
            continue
        cat, sub = cl
        pois.append({
            "osm_key": f"{el['type'][0]}{el['id']}", "category": cat, "subcategory": (sub or "")[:48] or None,
            "name": (tags.get("name") or "")[:200] or None, "brand": (tags.get("brand") or "")[:120] or None,
            "tags": {k: v for k, v in tags.items() if k in (
                "shop", "amenity", "brand", "name", "population", "place", "office", "opening_hours",
                "addr:postcode", "addr:street", "religion", "railway", "station")},
            "geom": f"SRID=4326;POINT({lon} {lat})", "h3_9": h3.latlng_to_cell(lat, lon, FINE_RES),
        })
    return pois, roads


def synthetic_elements(bbox):
    """OFFLINE_DEMO only: deterministic fake OSM data so the app runs without network."""
    s, w, n, e = bbox
    seed = int(hashlib.md5(f"{s:.3f}{w:.3f}".encode()).hexdigest()[:8], 16)
    rnd = random.Random(seed)
    els, i = [], 1
    area = (n - s) * (e - w) * 111 * 108  # km2
    mix = [("shop", "supermarket", 0.6), ("shop", "convenience", 12), ("amenity", "pharmacy", 4),
           ("shop", "bakery", 3), ("amenity", "school", 3), ("amenity", "clinic", 3), ("amenity", "bank", 3),
           ("amenity", "place_of_worship", 3), ("amenity", "restaurant", 8), ("office", "company", 3)]
    for k, v, per_km2 in mix:
        for _ in range(int(per_km2 * area * rnd.uniform(0.4, 1.6))):
            els.append({"type": "node", "id": i, "lat": rnd.uniform(s, n), "lon": rnd.uniform(w, e),
                        "tags": {k: v, "name": f"Synthetic {v} {i}"}})
            i += 1
    for _ in range(int(5 * area)):
        els.append({"type": "node", "id": i, "lat": rnd.uniform(s, n), "lon": rnd.uniform(w, e),
                    "tags": {"highway": "bus_stop"}})
        i += 1
    step = 0.0011
    lat = s
    while lat < n:
        hw = "secondary" if rnd.random() < 0.12 else ("tertiary" if rnd.random() < 0.2 else "residential")
        if rnd.random() < 0.85:
            x0 = rnd.uniform(w, e)
            els.append({"type": "way", "id": 10_000_000 + i, "tags": {"highway": hw, "name": f"Synthetic Street {i}"},
                        "geometry": [{"lat": lat, "lon": x0}, {"lat": lat, "lon": min(e, x0 + rnd.uniform(0.002, 0.008))}]})
            i += 1
        lat += step * rnd.uniform(0.5, 1.5)
    lon = w
    while lon < e:
        if rnd.random() < 0.7:
            y0 = rnd.uniform(s, n)
            els.append({"type": "way", "id": 10_000_000 + i, "tags": {"highway": "residential", "name": f"Synthetic Cross St {i}"},
                        "geometry": [{"lat": y0, "lon": lon}, {"lat": min(n, y0 + rnd.uniform(0.002, 0.006)), "lon": lon}]})
            i += 1
        lon += step * rnd.uniform(0.5, 1.5)
    return els


def snap_bbox(bbox, step=0.01):
    """Round outward to a 0.01° grid so neighbouring requests share cached downloads."""
    s, w, n, e = bbox
    return (math.floor(s / step) * step, math.floor(w / step) * step,
            math.ceil(n / step) * step, math.ceil(e / step) * step)


TILE_DEG = 0.02  # ~2.2 km x 2.2 km. Small tiles keep each Overpass response (and RAM) small.


def _tiles(bbox):
    s, w, n, e = bbox
    out, lat = [], s
    while lat < n - 1e-9:
        lon = w
        while lon < e - 1e-9:
            out.append((round(lat, 4), round(lon, 4), round(min(lat + TILE_DEG, n), 4), round(min(lon + TILE_DEG, e), 4)))
            lon += TILE_DEG
        lat += TILE_DEG
    return out


def _fresh_fetch(db, tile, max_age):
    return db.execute(
        select(OsmFetch).where(
            OsmFetch.kind == "pois_roads",
            OsmFetch.fetched_at >= max_age,
            func.ST_Covers(OsmFetch.bbox, func.ST_GeomFromEWKT(bbox_wkt(tile))),
        ).order_by(OsmFetch.fetched_at.desc()).limit(1)
    ).scalar_one_or_none()


def _ingest(db, elements, source, now):
    pois, roads = parse_elements(elements)
    for chunk in _chunks(pois, 500):
        stmt = insert(OsmPoi).values([{**p, "source": source, "fetched_at": now} for p in chunk])
        db.execute(stmt.on_conflict_do_update(index_elements=["osm_key"], set_={
            c: stmt.excluded[c] for c in ("category", "subcategory", "name", "brand", "tags", "geom", "h3_9",
                                          "source", "fetched_at")}))
    for chunk in _chunks(roads, 500):
        stmt = insert(OsmRoad).values([{**r, "source": source, "fetched_at": now} for r in chunk])
        db.execute(stmt.on_conflict_do_update(index_elements=["osm_id"], set_={
            c: stmt.excluded[c] for c in ("road_class", "highway", "name", "geom", "length_m", "h3_9",
                                          "source", "fetched_at")}))
    return len(pois), len(roads)


def ensure_osm(db: Session, bbox) -> dict:
    """Make sure osm_poi/osm_road hold fresh data for bbox. Downloads tile by tile (each tile is
    committed and logged), so memory stays small on a 512 MB free instance and a failure halfway
    resumes from the next missing tile. Returns provenance info."""
    s = get_settings()
    bbox = snap_bbox(bbox, TILE_DEG)
    max_age = utcnow() - timedelta(days=s.osm_cache_days)
    hit = _fresh_fetch(db, bbox, max_age)
    if hit:
        return {"source": hit.source, "fetched_at": hit.fetched_at.isoformat(), "cached": True,
                "endpoint": hit.endpoint, "elements": hit.element_count}

    total = {"elements": 0, "pois": 0, "roads": 0, "tiles": 0, "tiles_cached": 0}
    source, endpoint, last = None, None, None
    for tile in _tiles(bbox):
        cached = _fresh_fetch(db, tile, max_age)
        if cached:
            total["tiles_cached"] += 1
            source, last = cached.source, cached.fetched_at
            continue
        if s.offline_demo:
            elements, endpoint, source = synthetic_elements(tile), "synthetic-generator", "synthetic"
        else:
            data, endpoint = _post_overpass(_overpass_query(tile))
            if data.get("remark") and "error" in data["remark"].lower():
                raise OsmError("Overpass returned a partial result: " + data["remark"][:200])
            elements, source = data.get("elements", []), "overpass"
            del data
        now = utcnow()
        np_, nr = _ingest(db, elements, source, now)
        db.add(OsmFetch(kind="pois_roads", bbox=bbox_wkt(tile), source=source, endpoint=endpoint,
                        element_count=len(elements), fetched_at=now))
        db.commit()
        total["elements"] += len(elements)
        total["pois"] += np_
        total["roads"] += nr
        total["tiles"] += 1
        last = now
        del elements
        gc.collect()
    return {"source": source, "fetched_at": last.isoformat() if last else None,
            "cached": total["tiles"] == 0, "endpoint": endpoint, **total}


def building_count(db: Session, bbox):
    """Total OSM building footprints in bbox (a residential-density proxy). Non-fatal."""
    s = get_settings()
    bbox = tuple(round(x, 4) for x in bbox)
    key = "bldcount:" + ",".join(map(str, bbox))
    row = db.get(ExternalCache, key)
    if row and utcnow() - row.fetched_at < timedelta(days=s.osm_cache_days):
        return row.payload
    if s.offline_demo:
        rnd = random.Random(key)
        area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) * 111 * 108
        payload = {"count": int(area * rnd.uniform(600, 2500)), "source": "synthetic"}
    else:
        q = f"[out:json][timeout:90];way[\"building\"]({bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]});out count;"
        try:
            data, endpoint = _post_overpass(q, timeout=100)
            tags = (data.get("elements") or [{}])[0].get("tags", {})
            payload = {"count": int(tags.get("ways", tags.get("total", 0))), "source": "overpass"}
        except (OsmError, ValueError) as e:
            return {"count": None, "source": "unavailable", "error": str(e)[:200]}
    payload["fetched_at"] = utcnow().isoformat()
    if row:
        row.payload, row.fetched_at = payload, utcnow()
    else:
        db.add(ExternalCache(key=key, payload=payload))
    db.commit()
    return payload


def _chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def osm_freshness(db: Session):
    row = db.execute(text("select max(fetched_at), count(*) from osm_fetch")).one()
    return {"last_fetch": row[0].isoformat() if row[0] else None, "fetches": row[1]}
