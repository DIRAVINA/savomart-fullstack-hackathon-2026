"""Load pincode boundaries (OGD India "All India Pincode Boundary" GeoJSON) for the Chennai region.

    python scripts/ingest_pincodes.py path/to/pincode_boundaries.geojson [--pin-field Pincode] [--name-field Office_Name]

Only features intersecting the Chennai Metropolitan Area are kept; invalid geometries are repaired.
Once loaded, selecting an area "by pincode" uses the real boundary instead of a Nominatim centroid buffer."""
import argparse

from _common import clean_multipolygon, read_features

from app.db import SessionLocal, init_db
from app.models import PincodeBoundary

ap = argparse.ArgumentParser()
ap.add_argument("path")
ap.add_argument("--pin-field", default=None)
ap.add_argument("--name-field", default=None)
a = ap.parse_args()

init_db()
db = SessionLocal()
kept = skipped = 0
for f in read_features(a.path):
    p = f.get("properties") or {}
    pin = str(p.get(a.pin_field) if a.pin_field else next((p[k] for k in p if "pin" in k.lower()), "")).strip()[:6]
    if not (pin.isdigit() and len(pin) == 6):
        skipped += 1
        continue
    wkt = clean_multipolygon(f["geometry"])
    if not wkt:
        skipped += 1
        continue
    name = p.get(a.name_field) if a.name_field else next((p[k] for k in p if "office" in k.lower() or "name" in k.lower()), None)
    db.merge(PincodeBoundary(pincode=pin, office_name=(str(name)[:120] if name else None), geom=wkt))
    kept += 1
db.commit()
print(f"Loaded {kept} Chennai-region pincode boundaries ({skipped} skipped: outside CMA, bad pin or empty geometry)")
