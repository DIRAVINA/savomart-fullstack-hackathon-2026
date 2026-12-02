"""Small helpers to turn ORM rows (with PostGIS columns) into JSON."""

from geoalchemy2.elements import WKBElement, WKTElement
from geoalchemy2.shape import to_shape
from shapely import wkt
from shapely.geometry import mapping


def _shape(geom):
    if isinstance(geom, (WKBElement, WKTElement)):
        return to_shape(geom)
    if isinstance(geom, str):  # freshly assigned EWKT that hasn't been reloaded from the DB
        return wkt.loads(geom.split(";", 1)[-1])
    raise TypeError(f"Unsupported geometry value {type(geom)}")


def point(geom):
    if geom is None:
        return None
    p = _shape(geom)
    return {"lat": p.y, "lon": p.x}


def geojson(geom):
    return mapping(_shape(geom)) if geom is not None else None


def ts(v):
    return v.isoformat() if v else None
