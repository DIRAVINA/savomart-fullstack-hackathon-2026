import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shapely.geometry import MultiPolygon, shape  # noqa: E402
from shapely.validation import make_valid  # noqa: E402

CMA = (79.55, 12.45, 80.45, 13.60)  # w, s, e, n


def read_features(path):
    with open(path, encoding="utf-8") as f:
        gj = json.load(f)
    return gj["features"] if gj.get("type") == "FeatureCollection" else [gj]


def clean_multipolygon(geom_json):
    """Fix invalid rings, drop non-area parts, force MultiPolygon. Returns None if outside Chennai."""
    g = make_valid(shape(geom_json))
    if g.geom_type == "GeometryCollection":
        polys = [x for x in g.geoms if x.geom_type in ("Polygon", "MultiPolygon")]
        g = polys[0] if len(polys) == 1 else MultiPolygon([p for x in polys for p in getattr(x, "geoms", [x])])
    if g.geom_type == "Polygon":
        g = MultiPolygon([g])
    if g.geom_type != "MultiPolygon" or g.is_empty:
        return None
    w, s, e, n = g.bounds
    if e < CMA[0] or w > CMA[2] or n < CMA[1] or s > CMA[3]:
        return None
    return "SRID=4326;" + g.wkt


def to_int(v):
    try:
        return int(float(str(v).replace(",", "")))
    except (TypeError, ValueError):
        return None
