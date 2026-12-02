import h3

from app.services.llm import check_grounding
from app.services.osm import classify_poi, classify_road
from app.services.scoring import grade_for, pw, score_area
from app.services.survey import reuse_decision, split_cells


def test_piecewise_clamps_and_interpolates():
    pts = [(0, 0), (10, 100)]
    assert pw(-5, pts) == 0 and pw(50, pts) == 100 and pw(5, pts) == 50
    assert pw(None, pts) is None


def base_features(**kw):
    f = dict(bld_per_km2=1500, lane_km_per_km2=10, anchors_per_km2=30, major_km_per_km2=2.5, transit_per_km2=8,
             organised_per_km2=1.5, kirana_per_km2=10, stores_available=True, savomart_nearest_m=3000,
             savomart_within_2km=0)
    f.update(kw)
    return f


def test_score_is_sum_of_contributions_and_weights_sum_to_one():
    score, grade, items = score_area(base_features())
    assert abs(sum(i["weight"] for i in items) - 1) < 1e-9
    assert abs(score - sum(i["contribution"] for i in items)) < 0.2
    assert grade == grade_for(score)


def test_cannibalisation_lowers_score():
    far, _, _ = score_area(base_features(savomart_nearest_m=3000))
    near, _, _ = score_area(base_features(savomart_nearest_m=300))
    assert near < far - 10


def test_missing_store_data_is_neutral_not_zero():
    _, _, items = score_area(base_features(stores_available=False, savomart_nearest_m=None))
    assert next(i for i in items if i["key"] == "network")["score"] == 50


def test_classification():
    assert classify_poi({"shop": "supermarket", "name": "X"})[0] == "organised_grocery"
    assert classify_poi({"shop": "convenience", "name": "Reliance Smart Point"})[0] == "organised_grocery"
    assert classify_poi({"shop": "convenience", "name": "Murugan Stores"})[0] == "kirana"
    assert classify_poi({"amenity": "pharmacy"})[0] == "daily_needs"
    assert classify_poi({"amenity": "bench"}) is None
    assert classify_road({"highway": "service", "service": "parking_aisle"}) is None
    assert classify_road({"highway": "residential"}) == "lane"
    assert classify_road({"highway": "primary"}) == "major"


def test_grounding_rejects_invented_numbers():
    facts = {"score": 72.4, "counts": {"organised_grocery": 3}, "savomart_nearest_m": 2400, "area_km2": 13.9}
    ok = check_grounding("The area scores 72.4 with the nearest store 2400 m (2.4 km) away over 13.9 km².", facts)
    assert ok["grounded"], ok
    bad = check_grounding("About 45,000 people live here and the score is 72.", facts)
    assert not bad["grounded"] and "45,000" in bad["unknown_numbers"]


def test_split_is_a_partition_and_balanced():
    center = (12.98, 80.22)
    cells = h3.grid_disk(h3.latlng_to_cell(*center, 9), 5)
    weights = {c: 100 + (int(c[-3:], 16) % 400) for c in cells}
    groups = split_cells(weights, center, 4)
    flat = [c for g in groups for c in g]
    assert sorted(flat) == sorted(cells)  # every cell exactly once -> non-overlapping, complete
    loads = [sum(weights[c] for c in g) for g in groups]
    assert max(loads) / min(loads) < 1.6


def test_split_more_units_than_cells():
    c0 = h3.latlng_to_cell(12.98, 80.22, 9)
    cells = {c0: 10.0, h3.grid_ring(c0, 1)[0]: 5.0}
    assert len(split_cells(cells, (12.98, 80.22), 5)) == 2


def test_reuse_decision():
    totals = {"a": 1000, "b": 1000, "c": 1000, "d": 0}
    surveyed = {"a": 900, "b": 800, "c": 100}
    d = reuse_decision(totals, surveyed, 0.8)
    assert d["covered"] == ["a", "b"] and d["to_survey"] == ["c"] and not d["reuse_all"]
    d2 = reuse_decision(totals, {"a": 1000, "b": 1000, "c": 700}, 0.8)
    assert d2["reuse_all"]
