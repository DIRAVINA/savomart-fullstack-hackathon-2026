"""Pre-download OSM data for a list of Chennai localities so the first demo analyses are instant.

    python scripts/warm_cache.py "Velachery" "Anna Nagar" "Tambaram" "Adyar" "Porur"
"""
import sys

import _common  # noqa: F401

from app.db import SessionLocal, init_db
from app.services import geo, osm

init_db()
db = SessionLocal()
for name in sys.argv[1:]:
    r = geo.resolve_selection(db, "locality", name)
    info = osm.ensure_osm(db, geo.cells_bbox(r["cells"], pad_m=400))
    print(f"{name}: {len(r['cells'])} cells, {info}")
