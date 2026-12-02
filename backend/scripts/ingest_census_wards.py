"""Load ward polygons with Census population/households so area reports can show real people counts.

    python scripts/ingest_census_wards.py wards.geojson --pop-field TOT_P --hh-field No_HH --name-field WARD_NAME \
        --source "Census of India 2011, Primary Census Abstract (ward level), Chennai"

Typical recipe: download Chennai ward boundaries (Greater Chennai Corporation / OSM admin_level=10) and the
Census PCA ward table (censusindia.gov.in), join them on ward number in QGIS or pandas, export GeoJSON.
Population is apportioned to analysed areas by intersected area share (see scoring.area_features)."""
import argparse

from _common import clean_multipolygon, read_features, to_int

from app.db import SessionLocal, init_db
from app.models import CensusWard

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--pop-field", required=True)
ap.add_argument("--hh-field")
ap.add_argument("--name-field", default="name")
ap.add_argument("--source", required=True)
ap.add_argument("--replace", action="store_true", help="delete existing wards first")
a = ap.parse_args()

init_db()
db = SessionLocal()
if a.replace:
    db.query(CensusWard).delete()
kept = 0
for f in read_features(a.path):
    p = f.get("properties") or {}
    pop = to_int(p.get(a.pop_field))
    wkt = clean_multipolygon(f["geometry"])
    if pop is None or pop < 0 or not wkt:
        continue
    db.add(CensusWard(name=str(p.get(a.name_field) or "ward")[:120], population=pop,
                      households=to_int(p.get(a.hh_field)) if a.hh_field else None, source=a.source[:200], geom=wkt))
    kept += 1
db.commit()
print(f"Loaded {kept} wards")
