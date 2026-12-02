"""End-to-end M1 -> M2 -> M3 loop through the HTTP API (OFFLINE_DEMO synthetic OSM, jobs inline)."""
import uuid
from datetime import datetime, timezone

import h3

from .conftest import H

MGR, EXE, SMGR, SEX1, SEX2 = 1, 2, 4, 5, 6
VELACHERY = (12.9791, 80.2209)


def test_roles_enforced(client):
    assert client.get("/api/areas").status_code == 401
    r = client.post("/api/areas", headers=H(EXE), json={"selection_type": "cells", "cells": []})
    assert r.status_code == 403


def test_full_loop(client):
    # ---------------- M1: manager selects grid cells and runs the analysis
    cells = sorted(h3.grid_disk(h3.latlng_to_cell(*VELACHERY, 8), 1))
    r = client.post("/api/areas", headers=H(MGR), json={"name": "Velachery test", "selection_type": "cells", "cells": cells})
    assert r.status_code == 200, r.text
    rep = client.get(f"/api/areas/{r.json()['id']}", headers=H(MGR)).json()
    assert rep["status"] == "done", rep.get("error")
    assert 0 <= rep["score"] <= 100 and rep["grade"]
    assert abs(rep["score"] - sum(b["contribution"] for b in rep["breakdown"])) < 0.3
    assert rep["hotspots"] and rep["data_sources"] and rep["narrative_source"] == "template"
    assert any("SYNTHETIC" in s["name"] for s in rep["data_sources"])  # synthetic data is labelled
    # bad selection
    assert client.post("/api/areas", headers=H(MGR), json={"selection_type": "cells", "cells": ["nope"]}).status_code == 422
    # compare
    r2 = client.post(f"/api/areas/{rep['id']}/rerun", headers=H(MGR)).json()
    cmp_ = client.get(f"/api/areas/compare?ids={rep['id']},{r2['id']}", headers=H(MGR)).json()
    assert len(cmp_) == 2

    # ---------------- M2: manager directs an executive to hotspot #1
    hs = rep["hotspots"][0]
    t = client.post("/api/scout-tasks", headers=H(MGR), json={
        "title": "Scout hotspot 1", "report_id": rep["id"], "hotspot_cell": hs["cell"], "assigned_to": EXE}).json()
    mine = client.get("/api/scout-tasks", headers=H(EXE)).json()
    assert any(x["id"] == t["id"] for x in mine)

    lat, lon = hs["lat"], hs["lon"]
    body = {"title": "Ground floor unit, test", "lat": lat, "lon": lon, "device_lat": lat, "device_lon": lon,
            "gps_accuracy_m": 8, "scout_task_id": t["id"], "rent_monthly": 150000, "carpet_sqft": 2200,
            "frontage_ft": 30, "floor": "ground", "parking_slots": 3, "power_kva": 20}
    p = client.post("/api/properties", headers=H(EXE), json=body)
    assert p.status_code == 200, p.text
    pid = p.json()["id"]
    # duplicate guard + override
    dup = client.post("/api/properties", headers=H(EXE), json={**body, "lat": lat + 0.0001})
    assert dup.status_code == 409 and dup.json()["detail"]["duplicates"]
    # wrong pin outside Chennai
    assert client.post("/api/properties", headers=H(EXE), json={**body, "lat": 19.07, "lon": 72.87}).status_code == 422
    # implausible rent gets flagged, not silently stored
    p2 = client.post("/api/properties", headers=H(EXE), json={**body, "lat": lat + 0.003, "rent_monthly": 15,
                                                              "device_lat": lat + 0.01, "confirm_not_duplicate": True}).json()
    codes = {f["code"] for f in p2["flags"]}
    assert {"rent_implausible", "pin_far_from_device"} <= codes

    d = client.get(f"/api/properties/{pid}", headers=H(MGR)).json()
    assert d["eval_status"] == "done" and d["evaluations"][0]["recommendation"] in ("PROCEED", "REVIEW", "REJECT")
    assert d["evaluations"][0]["insights"] or d["evaluations"][0]["risks"]

    # pipeline: exec can't move stages; reject needs a reason; history recorded
    assert client.post(f"/api/properties/{pid}/transition", headers=H(EXE), json={"to_stage": "SHORTLISTED"}).status_code == 403
    assert client.post(f"/api/properties/{pid}/transition", headers=H(MGR), json={"to_stage": "APPROVED"}).status_code == 409
    assert client.post(f"/api/properties/{pid}/transition", headers=H(MGR), json={"to_stage": "REJECTED"}).status_code == 422
    assert client.post(f"/api/properties/{pid}/transition", headers=H(MGR), json={"to_stage": "SHORTLISTED", "note": "good"}).status_code == 200

    # ---------------- M3: catchment study
    c = client.post("/api/catchments", headers=H(MGR), json={"target_type": "property", "property_id": pid, "radius_m": 600})
    assert c.status_code == 200, c.text
    cid = c.json()["id"]
    cd = client.get(f"/api/catchments/{cid}", headers=H(SMGR)).json()
    assert cd["status"] == "requested", cd
    assert client.get(f"/api/properties/{pid}", headers=H(MGR)).json()["stage"] == "CATCHMENT_STUDY"
    # duplicate open request blocked
    assert client.post("/api/catchments", headers=H(MGR), json={"target_type": "property", "property_id": pid}).status_code == 409

    preview = client.post(f"/api/catchments/{cid}/plan", headers=H(SMGR), json={"units": 3, "commit": False}).json()
    assert len(preview) == 3
    all_cells = [c for u in preview for c in u["cells"]]
    assert len(all_cells) == len(set(all_cells))  # non-overlapping
    client.post(f"/api/catchments/{cid}/plan", headers=H(SMGR), json={"units": 3, "commit": True})
    assert client.post(f"/api/catchments/{cid}/auto-assign", headers=H(SMGR)).json()["assigned"] == 3
    cd = client.get(f"/api/catchments/{cid}", headers=H(SMGR)).json()
    assert all(u["assigned_to"] in (SEX1, SEX2) for u in cd["units"])

    # executives survey every lane; one item is sent twice (offline retry) and must not duplicate
    for sex in (SEX1, SEX2):
        for u in client.get("/api/field/units", headers=H(sex)).json():
            ud = client.get(f"/api/field/units/{u['id']}", headers=H(sex)).json()
            items = []
            for i, ln in enumerate(ud["lanes"]):
                status = "skipped" if i % 7 == 6 else "done"
                items.append({"client_id": str(uuid.uuid4()), "lane_id": ln["id"], "status": status,
                              "captured_at": datetime.now(timezone.utc).isoformat(),
                              "data": {"households": 40 + i, "affluence": 3, "building_mix": "mixed",
                                       "footfall": "medium", "kirana_count": 1} if status == "done"
                              else {"skip_reason": "no_access"}})
            if items:
                res = client.post("/api/field/sync", headers=H(sex), json={"items": items + items[:1]}).json()
                assert all(x["ok"] for x in res["results"]) and res["results"][-1].get("duplicate")
    # someone else's lane is rejected
    bad = client.post("/api/field/sync", headers=H(SEX1), json={"items": [{"client_id": "x" * 10, "lane_id": 999999,
                      "status": "done", "data": {"households": 1}, "captured_at": datetime.now(timezone.utc).isoformat()}]})
    assert not bad.json()["results"][0]["ok"]

    cd = client.get(f"/api/catchments/{cid}", headers=H(MGR)).json()
    assert cd["status"] == "completed", cd["status"]
    assert cd["insights"]["households_estimated"] and cd["insights"]["affluence_avg"] == 3

    d = client.get(f"/api/properties/{pid}", headers=H(MGR)).json()
    latest = d["evaluations"][0]
    assert latest["catchment_id"] == cid and latest["version"] >= 2
    assert any(b["key"] == "catchment" for b in latest["breakdown"])

    # ---------------- reuse: a new property inside the surveyed catchment needs no new survey
    p3 = client.post("/api/properties", headers=H(EXE), json={**body, "title": "Nearby unit", "lat": lat + 0.0008,
                                                              "lon": lon, "device_lat": lat + 0.0008,
                                                              "confirm_not_duplicate": True}).json()
    client.post(f"/api/properties/{p3['id']}/transition", headers=H(MGR), json={"to_stage": "SHORTLISTED"})
    c2 = client.post("/api/catchments", headers=H(MGR), json={"target_type": "property", "property_id": p3["id"],
                                                              "radius_m": 450}).json()
    c2d = client.get(f"/api/catchments/{c2['id']}", headers=H(MGR)).json()
    assert c2d["reuse_info"]["coverage"] > 0.5
    assert c2d["status"] in ("reused", "requested")
    if c2d["status"] == "reused":
        assert cid in c2d["insights"]["reused_from_requests"]

    inbox = client.get("/api/inbox", headers=H(EXE)).json()
    assert inbox["activity"]
