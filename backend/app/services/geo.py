"""Geometry + H3 helpers and Nominatim geocoding (rate-limited, cached)."""

import math
import threading
import time
from datetime import timedelta

import h3
import httpx
from shapely.geometry import MultiPolygon, Polygon, mapping, shape
from shapely.ops import unary_union
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ExternalCache, PincodeBoundary, utcnow

SELECT_RES = 8  # ~0.74 km2 hexes: what a manager clicks on the map
FINE_RES = 9  # ~0.1 km2 hexes: hotspots, survey work-unit building blocks

# Chennai Metropolitan Area envelope (generous) used to reject wrong pins / geocodes.
CMA_BBOX = (12.45, 79.55, 13.60, 80.45)  # south, west, north, east
CHENNAI_CENTER = (13.0604, 80.2496)


class GeoError(Exception):
    pass


def in_cma(lat: float, lon: float) -> bool:
    s, w, n, e = CMA_BBOX
    return s <= lat <= n and w <= lon <= e


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def cell_polygon(cell: str) -> Polygon:
    return Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(cell)])


def cells_geometry(cells) -> MultiPolygon:
    geom = unary_union([cell_polygon(c) for c in cells])
    if isinstance(geom, Polygon):
        geom = MultiPolygon([geom])
    return geom


def cells_wkt(cells) -> str:
    return "SRID=4326;" + cells_geometry(cells).wkt


def point_wkt(lat: float, lon: float) -> str:
    return f"SRID=4326;POINT({lon} {lat})"


def cells_bbox(cells, pad_m: float = 0):
    g = cells_geometry(cells)
    w, s, e, n = g.bounds
    return pad_bbox((s, w, n, e), pad_m)


def pad_bbox(bbox, pad_m):
    s, w, n, e = bbox
    dlat = pad_m / 111_320
    dlon = pad_m / (111_320 * math.cos(math.radians((s + n) / 2)))
    return (s - dlat, w - dlon, n + dlat, e + dlon)


def bbox_wkt(bbox) -> str:
    s, w, n, e = bbox
    return f"SRID=4326;POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"


def cells_center(cells):
    c = cells_geometry(cells).centroid
    return c.y, c.x


def disk_cells(lat, lon, radius_m, res=FINE_RES):
    """All cells at `res` whose centre lies within radius_m of the point."""
    edge = h3.average_hexagon_edge_length(res, "m")
    k = max(1, math.ceil(radius_m / (edge * 1.5)) + 1)
    origin = h3.latlng_to_cell(lat, lon, res)
    out = []
    for c in h3.grid_disk(origin, k):
        clat, clon = h3.cell_to_latlng(c)
        if haversine_m(lat, lon, clat, clon) <= radius_m:
            out.append(c)
    return out or [origin]


def children(cells, res=FINE_RES):
    out = []
    for c in cells:
        out.extend(h3.cell_to_children(c, res))
    return out


def polygon_to_cells(geojson_geom: dict, res=SELECT_RES, max_cells=60):
    geom = shape(geojson_geom)
    if geom.geom_type not in ("Polygon", "MultiPolygon"):
        return []
    cells = set()
    polys = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    for p in polys:
        cells.update(h3.geo_to_cells(mapping(p), res))
    # tiny polygons may contain no cell centre: fall back to the cell at the centroid
    if not cells:
        c = geom.centroid
        cells.add(h3.latlng_to_cell(c.y, c.x, res))
    cells = sorted(cells)
    if len(cells) > max_cells:
        raise GeoError(
            f"That boundary covers {len(cells)} grid cells (~{len(cells) * 0.74:.0f} km²). "
            f"Pick a smaller locality or select up to {max_cells} cells by hand."
        )
    return cells


# ------------------------------------------------------------------ Nominatim
_nominatim_lock = threading.Lock()
_last_call = [0.0]


def _cache_get(db: Session, key: str, max_age: timedelta):
    row = db.get(ExternalCache, key)
    if row and utcnow() - row.fetched_at < max_age:
        return row.payload
    return None


def _cache_put(db: Session, key: str, payload):
    row = db.get(ExternalCache, key)
    if row:
        row.payload, row.fetched_at = payload, utcnow()
    else:
        db.add(ExternalCache(key=key, payload=payload))
    db.commit()


def nominatim(db: Session, path: str, params: dict):
    """Respect the Nominatim usage policy: <=1 req/s, identifying UA, cache results."""
    s = get_settings()
    key = "nominatim:" + path + ":" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    cached = _cache_get(db, key[:300], timedelta(days=30))
    if cached is not None:
        return cached["data"]
    if s.offline_demo:
        raise GeoError("Geocoding is unavailable in OFFLINE_DEMO mode; select grid cells instead.")
    with _nominatim_lock:
        wait = 1.1 - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = httpx.get(
                f"{s.nominatim_url}/{path}",
                params={**params, "format": "jsonv2"},
                headers={"User-Agent": s.http_user_agent, "Accept-Language": "en"},
                timeout=20,
            )
            r.raise_for_status()
            data = r.json()
        except httpx.HTTPStatusError as e:
            raise GeoError(f"Nominatim refused the request (HTTP {e.response.status_code}).")
        except httpx.HTTPError as e:
            raise GeoError(f"Nominatim unavailable ({e.__class__.__name__}).")
        finally:
            _last_call[0] = time.time()
    _cache_put(db, key[:300], {"data": data})
    return data


PHOTON_URL = "https://photon.komoot.io"


def photon(db: Session, path: str, params: dict):
    """Fallback geocoder (OSM data, run by Komoot). Used when Nominatim blocks cloud IPs."""
    s = get_settings()
    key = "photon:" + path + ":" + "&".join(f"{k}={params[k]}" for k in sorted(params))
    cached = _cache_get(db, key[:300], timedelta(days=30))
    if cached is not None:
        return cached["data"]
    try:
        r = httpx.get(f"{PHOTON_URL}/{path}", params=params, headers={"User-Agent": s.http_user_agent}, timeout=20)
        r.raise_for_status()
        data = r.json().get("features", [])
    except httpx.HTTPError as e:
        raise GeoError(f"Place search is unavailable right now ({e.__class__.__name__}). "
                       "Use 'Pick grid cells' instead.")
    _cache_put(db, key[:300], {"data": data})
    return data


def _photon_search(db: Session, q: str, limit=6):
    s, w, n, e = CMA_BBOX
    feats = photon(db, "api", {"q": q if "chennai" in q.lower() else f"{q} Chennai", "limit": limit,
                               "bbox": f"{w},{s},{e},{n}", "lang": "en"})
    out = []
    for f in feats:
        lon, lat = f["geometry"]["coordinates"][:2]
        if not in_cma(lat, lon):
            continue
        p = f.get("properties", {})
        label = ", ".join(x for x in [p.get("name"), p.get("district"), p.get("city"), p.get("postcode")] if x)
        out.append({"lat": lat, "lon": lon, "name": p.get("name"), "label": label, "postcode": p.get("postcode"),
                    "extent": p.get("extent"), "type": p.get("osm_value")})
    return out


def _cells_from_extent(lat, lon, extent):
    """Photon gives a bbox [minLon, maxLat, maxLon, minLat] for areas; polyfill it, else 2-ring buffer."""
    if extent and len(extent) == 4:
        w, n, e, s = extent
        poly = {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}
        try:
            cells = polygon_to_cells(poly)
            if len(cells) >= 4:
                return cells, "OSM place extent (via Photon)"
        except GeoError:
            pass
    return sorted(h3.grid_disk(h3.latlng_to_cell(lat, lon, SELECT_RES), 2)), \
        "Place centroid (via Photon) + 2-ring hex buffer (~2 km radius)"


def search_places(db: Session, q: str):
    s, w, n, e = CMA_BBOX
    try:
        data = nominatim(db, "search", {"q": q if "chennai" in q.lower() else f"{q}, Chennai", "countrycodes": "in",
                                        "viewbox": f"{w},{n},{e},{s}", "bounded": 1, "limit": 6})
        return [{"label": d.get("display_name"), "lat": float(d["lat"]), "lon": float(d["lon"]), "type": d.get("type")}
                for d in data]
    except GeoError:
        return [{"label": r["label"], "lat": r["lat"], "lon": r["lon"], "type": r["type"]} for r in _photon_search(db, q)]


def reverse_geocode(db: Session, lat: float, lon: float):
    try:
        d = nominatim(db, "reverse", {"lat": round(lat, 5), "lon": round(lon, 5), "zoom": 18, "addressdetails": 1})
    except GeoError:
        try:
            feats = photon(db, "reverse", {"lat": round(lat, 5), "lon": round(lon, 5), "lang": "en"})
        except GeoError:
            return {}
        if not feats:
            return {}
        p = feats[0].get("properties", {})
        parts = [p.get("housenumber"), p.get("name"), p.get("street"), p.get("district"), p.get("city"), p.get("postcode")]
        return {"address": ", ".join(dict.fromkeys(x for x in parts if x)) or None,
                "locality": p.get("district") or p.get("locality") or p.get("city"),
                "pincode": (p.get("postcode") or "")[:6] or None}
    a = d.get("address", {}) if isinstance(d, dict) else {}
    return {
        "address": d.get("display_name") if isinstance(d, dict) else None,
        "locality": a.get("suburb") or a.get("neighbourhood") or a.get("city_district") or a.get("town"),
        "pincode": (a.get("postcode") or "")[:6] or None,
    }


def resolve_selection(db: Session, selection_type: str, value: str | None, cells=None):
    """Turn a manager's selection into a set of res-8 cells + a label + provenance."""
    if selection_type == "cells":
        cells = sorted(set(cells or []))
        if not cells:
            raise GeoError("Select at least one grid cell.")
        if len(cells) > 60:
            raise GeoError("Select at most 60 cells (~44 km²) per analysis.")
        for c in cells:
            if not h3.is_valid_cell(c) or h3.get_resolution(c) != SELECT_RES:
                raise GeoError(f"Invalid grid cell {c}.")
            lat, lon = h3.cell_to_latlng(c)
            if not in_cma(lat, lon):
                raise GeoError("Selected cells must be inside the Chennai Metropolitan Area.")
        return {"cells": cells, "label": value or f"{len(cells)} grid cells", "method": "Manual grid-cell selection"}

    value = (value or "").strip()
    if not value:
        raise GeoError("Enter a pincode or locality name.")

    if selection_type == "pincode":
        if not (value.isdigit() and len(value) == 6 and value.startswith("6")):
            raise GeoError("Chennai-region pincodes are 6 digits starting with 6 (e.g. 600042).")
        pb = db.get(PincodeBoundary, value)
        if pb is not None:
            from geoalchemy2.shape import to_shape

            cells = polygon_to_cells(mapping(to_shape(pb.geom)))
            return {"cells": cells, "label": f"{value} {pb.office_name or ''}".strip(),
                    "method": "OGD India pincode boundary"}
        try:
            data = nominatim(db, "search", {"postalcode": value, "country": "India", "limit": 1})
        except GeoError:
            hits = _photon_search(db, value, limit=10)
            hit = next((h for h in hits if (h.get("postcode") or "").replace(" ", "") == value), None)
            if not hit:
                raise GeoError(f"Couldn't find pincode {value}. Try the locality name, or pick cells.")
            data = [{"lat": hit["lat"], "lon": hit["lon"], "via": "Photon"}]
        if not data:
            raise GeoError(f"Couldn't find pincode {value}.")
        lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
        if not in_cma(lat, lon):
            raise GeoError(f"Pincode {value} is outside the Chennai Metropolitan Area.")
        cells = sorted(h3.grid_disk(h3.latlng_to_cell(lat, lon, SELECT_RES), 2))
        return {"cells": cells, "label": f"Pincode {value}",
                "method": f"{data[0].get('via', 'Nominatim')} pincode centroid + 2-ring hex buffer (~2 km radius)"}

    # locality
    s, w, n, e = CMA_BBOX
    try:
        data = nominatim(
            db,
            "search",
            {"q": f"{value}, Chennai", "countrycodes": "in", "viewbox": f"{w},{n},{e},{s}", "bounded": 1,
             "limit": 1, "polygon_geojson": 1},
        )
    except GeoError:
        hits = _photon_search(db, value, limit=3)
        if not hits:
            raise GeoError(f"Couldn't find '{value}' in Chennai. Check the spelling or pick cells.")
        h = hits[0]
        cells, method = _cells_from_extent(h["lat"], h["lon"], h["extent"])
        return {"cells": cells, "label": h["name"] or value, "method": method}
    if not data:
        raise GeoError(f"Couldn't find '{value}' in Chennai.")
    d = data[0]
    lat, lon = float(d["lat"]), float(d["lon"])
    gj = d.get("geojson") or {}
    cells = []
    method = "Nominatim locality centroid + 2-ring hex buffer (~2 km radius)"
    if gj.get("type") in ("Polygon", "MultiPolygon"):
        cells = polygon_to_cells(gj)
        method = "OSM administrative/locality boundary (via Nominatim)"
    if len(cells) < 4:
        cells = sorted(h3.grid_disk(h3.latlng_to_cell(lat, lon, SELECT_RES), 2))
        method = "Nominatim locality centroid + 2-ring hex buffer (~2 km radius)"
    label = d.get("name") or value
    return {"cells": cells, "label": label, "method": method}
