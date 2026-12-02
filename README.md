# Savo SiteScout: expansion intelligence for Savomart Chennai

From **"which area?"** → **"which property?"** → **"is the catchment right?"**, in one loop shared by four personas.

| | |
|---|---|
| **Live demo** | `https://<your-render-service>.onrender.com` ← *replace after deploying (see [Deploy](#deploy-to-render-free))* |
| **Video demo** | `<Google Drive link, "Anyone with the link can view">` |
| **Stack** | FastAPI · PostgreSQL + PostGIS · H3 · React + Leaflet · any OpenAI-compatible LLM (optional) |

---

## 1. The loop in 60 seconds

1. **BD Manager → Area intelligence.** Pick a Chennai area by **locality**, **pincode** or by **clicking H3 grid cells** on the map and run a *virtual analysis*. A background job pulls OSM shops/amenities/roads, building counts and Savomart's live store list, measures the area in PostGIS, and produces an **Area Fitness Report**: a 0–100 score with a factor-by-factor breakdown (every input, curve, weight and source is visible), a heatmap, the **top 5 hotspots to scout first** with reasons, and a summary whose numbers are machine-checked against the data. Reports are saved, timestamped with the data they used, re-runnable and **comparable side by side**.
2. **BD Manager → "Assign scout"** on a hotspot (or click anywhere on the Scouting map). The BD Executive gets the task on their phone.
3. **BD Executive (phone) → + Property.** GPS + draggable pin, address auto-filled by reverse-geocoding, details, rent, photos (compressed on-device). Duplicate pins within 60 m, pins outside Chennai, pins far from where the phone actually was, missing or implausible rent are all caught. The form autosaves locally.
4. **Automatic property evaluation** combines public data around the pin (lanes and anchors within 500 m, main-road distance, organised competitors within 1 km, nearest Savomart) with what the executive captured (size, frontage, floor, rent vs a clearly-labelled **MOCK** benchmark) → score, insights, risks and **PROCEED / REVIEW / REJECT (suggested)**.
5. **BD Manager → Property pipeline** (board + map). A "30-second" decision band on each property; stage moves with mandatory reasons for reject/hold; full who-did-what-why history; comments; "Fix data" (pin / rent) re-evaluates; print-to-PDF decision pack.
6. **BD Manager → Request catchment study** on a property (radius) or on an analysed area.
7. **Survey Manager** sees the request. The system has already mapped every lane in scope and **checked for reusable survey data**. They preview a split into *N* fair, non-overlapping work units, confirm, and assign (manually or "auto-assign by workload").
8. **Survey Executive (phone)** walks their unit lane by lane: households, building mix, affluence (1–5 with visual cues), kiranas, organised stores seen, footfall, lane condition, access. Works **offline**: drafts autosave, saves go to an outbox and sync when signal returns; the server de-duplicates.
9. Progress is live for both managers. When the last lane is in (or the manager closes early), data **rolls up into catchment insights** (estimated households, affluence, apartment share, competition) and the **linked property is re-evaluated** (new version, score diff shown). A later property inside the same catchment **reuses** the data instead of re-surveying.

## 2. Demo users (role switcher, top-right)

No passwords: pick a persona from the dropdown. Every API call carries `X-User-Id`, and **authorisation is enforced server-side per role** (e.g. an executive can't move pipeline stages or sync lanes that aren't theirs).

| User | Role | Lands on |
|---|---|---|
| Priya Raman | BD Manager | Area intelligence, Scouting, Pipeline, Catchment studies |
| Arun Kumar, Karthik S | BD Executive (mobile layout) | Tasks, + Property, My properties |
| Meena Iyer | Survey Manager | Requests → split → assign → progress |
| Ravi Shankar, Divya N | Survey Executive (mobile layout) | My work → lanes |

Seed data on first boot: two areas (Velachery, Tambaram West) are analysed on real OSM data, one scouting task, and three properties marked **DEMO** (illustrative listings; their numbers are invented and labelled as such).

## 3. Run locally

**Option A: Docker (simplest)**
```bash
cp backend/.env.example backend/.env    # add SAVOMART_STORES_TOKEN (+ optional LLM vars)
docker compose up --build               # → http://localhost:8000
```

**Option B: dev servers (hot reload)**
```bash
# 1. PostGIS
docker run -d --name sitescout-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=sitescout -p 5432:5432 postgis/postgis:16-3.4
# 2. API
cd backend && python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt && cp .env.example .env           # fill in the token
uvicorn app.main:app --reload --port 8000
# 3. Web (new terminal)
cd frontend && npm install && npm run dev                        # → http://localhost:5173 (proxies /api)
```
Tables are created on startup (`CREATE EXTENSION postgis` + SQLAlchemy `create_all`).

**Tests:** `cd backend && pytest -q` (needs a PostGIS DB `sitescout_test`; CI spins one up). Unit tests cover scoring maths, OSM classification, the LLM grounding guard, the survey splitter and the reuse rule; `test_flow.py` drives the **entire M1→M2→M3 loop through the HTTP API**, including role checks, duplicate/bad-pin handling, idempotent offline sync, catchment roll-up → property re-evaluation and reuse.

**No network?** `OFFLINE_DEMO=true` swaps Overpass/Nominatim/Stores for a deterministic synthetic generator so the app and tests run air-gapped. Everything produced that way is labelled **SYNTHETIC** in the UI.

## 4. Deploy to Render (free)

1. Push this repo to GitHub.
2. Render Dashboard → **New → Blueprint** → select the repo. `render.yaml` creates a free PostgreSQL (PostGIS works on Render Postgres 13+) and a free Docker web service.
3. When prompted, set `SAVOMART_STORES_TOKEN` (from the brief) and optionally `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`.
4. Wait for the build (~5 min). Open the URL; seed analyses run in the background for the first minute or two.

Free-tier caveats: the service sleeps after ~15 min idle (first request takes ~1 min), and Render's free Postgres expires after 30 days. For a longer-lived demo, point `DATABASE_URL` at a free Neon Postgres (`CREATE EXTENSION postgis` is supported) instead.

## 5. Architecture

```mermaid
flowchart LR
  subgraph Browser["React SPA (Vite)"]
    M[BD Manager<br/>desktop] ---|role switcher| E[BD Exec<br/>mobile]
    SM[Survey Manager] --- SE[Survey Exec<br/>mobile + offline outbox]
  end
  Browser -- "/api (X-User-Id)" --> API
  subgraph Server["Single container"]
    API[FastAPI routers<br/>areas · properties · catchments · field] --> SVC[Services<br/>scoring · property_eval · survey · llm]
    API -- submit --> JOBS[Background job pool<br/>status/stage/progress in DB]
    JOBS --> SVC
    SVC --> ING[Ingestion<br/>osm · stores · geo]
  end
  SVC <--> DB[(PostgreSQL + PostGIS<br/>H3 indexes)]
  ING --> OP[Overpass API<br/>3 mirrors] & NOM[Nominatim] & ST[Savomart Stores API]
  SVC -. facts JSON .-> LLM[LLM, OpenAI-compatible<br/>optional] -. text .-> GUARD{number<br/>grounding check}
```

* **One deployable.** FastAPI serves the built React app and `/api`. No CORS or second host to manage.
* **Long work never blocks a request.** Analyses, evaluations and catchment preparation run on an in-process thread pool. Rows carry `status / stage / progress / stage_log`; the UI polls and shows a stage checklist. Every completed stage persists its data (OSM rows, caches), so **Retry after a failure resumes cheaply**. On restart, interrupted jobs are flagged *failed: press Retry* rather than spinning forever.
* **Swappable providers by config:** LLM (any OpenAI-compatible endpoint), Overpass mirrors, Nominatim URL, stores endpoint.

## 6. Data model

All geometries are EPSG:4326; distances/areas use PostGIS `geography` so they're in metres.

| Table | Purpose / key columns |
|---|---|
| `users` | demo personas (`role`) |
| `osm_poi` | cleaned OSM features: `category` (organised_grocery, kirana, daily_needs, education, health, finance, worship, food, office, transit, place…), `brand`, `geom POINT` (GiST), `h3_9` |
| `osm_road` | `road_class` (major / connector / lane), `geom LINESTRING` (GiST), `length_m`, `h3_9` of midpoint |
| `osm_fetch` | log of every Overpass download with its `bbox POLYGON` → **spatial cache** (`ST_Covers`) |
| `savomart_store` | live store list (`geom`, raw payload) |
| `census_ward`, `pincode_boundary` | optional official layers loaded by scripts |
| `external_cache` | Nominatim / building-count / stores-meta cache |
| `area_report` | selection (`cells` res-8), `boundary MULTIPOLYGON`, job state, `features`, `breakdown`, `hotspots`, `cell_scores`, `narrative(+source, check)`, `data_sources` (with timestamps), `rerun_of` |
| `scout_task` | manager → executive, `center`, `radius_m`, link to report/hotspot |
| `property` | `location` + `device_location` + `gps_accuracy_m`, `details JSONB`, `quality_flags`, `stage`, latest score/recommendation, `duplicate_of` |
| `property_photo` | image bytes (in DB: free hosts have ephemeral disks) |
| `property_evaluation` | **versioned**: `trigger`, `score`, `recommendation`, `breakdown`, `insights`, `risks`, `features`, `catchment_id`, `data_sources` |
| `property_event` | audit trail: who, action, from→to stage, note, when |
| `catchment_request` | target (property/area), `cells` (res-9 scope), `survey_cells`, `reused_cells`, `reuse_info`, `boundary`, `status`, `insights` |
| `work_unit` | `cells`, `boundary`, `assigned_to`, `status`, `lane_count`, `length_m`, `color` |
| `lane` | snapshot of each OSM lane to survey (`osm_id`, `geom`, `h3_9`, `unit_id`, `status`) |
| `lane_survey` | captured data, **unique `client_id`** (idempotent sync), `osm_id` + `h3_9` (for reuse across studies), `captured_at` |
| `activity` | per-user / per-role feed behind the 🔔 |

**Why PostGIS + H3:** PostGIS does the real geometry (containment, buffers, clipped road lengths, KNN nearest store, geography distances). H3 gives a uniform grid that is perfect for *selection* (managers click hexes), *hotspot ranking* (compare like-sized cells), *survey splitting* (cells partition space, so units can't overlap) and *reuse* (cell-level coverage is easy to reason about).

## 7. Data sources and processing

| Source | Used for | How |
|---|---|---|
| **OpenStreetMap via Overpass API** (overpass-api.de + 2 mirrors) | shops, amenities, offices, transit, places with population; roads/lanes | One query per padded bbox, snapped outward to a 0.01° grid so neighbouring requests share downloads. Elements are **classified** into Savomart-relevant categories (`classify_poi`): supermarkets/department stores and branded chains (Reliance Smart, More, DMart, Nilgiris, Spencer's, Kannan…) → *organised grocery*; unbranded convenience/grocery → *kirana*, etc. Parking aisles/driveways/private service roads are dropped. Upserted by OSM id; logged in `osm_fetch`; 30-day freshness. |
| OSM building count (Overpass `out count`) | residential density proxy | bbox count, scaled to the hex area by area ratio (documented approximation) |
| **Nominatim** | locality/pincode → boundary or centroid; reverse geocoding for onboarding | ≤1 req/s with a global lock, identifying User-Agent, 30-day DB cache (usage policy). Locality polygons → H3 polyfill; points → 2-ring hex buffer (~2 km). |
| **Savomart Stores API** | proximity, coverage, cannibalisation | Schema isn't documented, so the parser walks the JSON for lat/lng pairs (flat or nested), sanity-checks they're in India, caches 6 h, falls back to last good copy. If unavailable the network factor is held **neutral (50)** and flagged. |
| OGD India pincode boundaries (optional) | exact pincode polygons | `python scripts/ingest_pincodes.py file.geojson`: clips to Chennai, repairs invalid geometries |
| Census of India ward data (optional) | people / households | `python scripts/ingest_census_wards.py wards.geojson --pop-field … --source …`: area-weighted apportionment into analysed areas |
| **MOCK** rent benchmark | rent sanity + commercial factor | No public rent data exists: bands of ₹45–120/sq ft/month by distance from Chennai Central. Labelled MOCK everywhere it appears. |
| **DEMO** seed properties | first-boot demo | three invented listings, labelled DEMO |

Map tiles © OpenStreetMap contributors (ODbL).

## 8. How scoring works (and why to trust it)

**Area Fitness (0–100)** = Σ weight × sub-score. Each sub-score is a piecewise-linear curve over a *measured* input; the report shows every input value, the curve output, the weight and the contribution.

| Factor | Weight | Inputs |
|---|---|---|
| Residential demand | 30% | OSM buildings/km², residential-lane km/km² |
| Daily-needs activity | 20% | pharmacies, bakeries, schools, clinics, banks, worship, offices per km² |
| Access & visibility | 15% | main-road km/km² (60%), bus stops & stations/km² (40%) |
| Competition gap | 15% | organised grocery/km² (kiranas shown, not scored: OSM under-maps them) |
| Savomart network fit | 20% | distance to nearest Savomart: <1.5 km penalised (cannibalisation), 2.5–5 km sweet spot, >8 km tapers (off-network) |

Grades: ≥75 Strong fit · 60–75 Promising · 45–60 Marginal · <45 Weak fit.

**Hotspots:** every res-9 hex (~0.1 km²) inside the area is scored on lanes in the cell, anchors and main roads in the cell + its ring, organised competition nearby, and halved if within 1 km of a Savomart. The top 5 that are at least 3 cells apart are returned with plain-language reasons.

**Property evaluation** (weights shift when a catchment study exists):

| Factor | No survey | With survey |
|---|---|---|
| Location & visibility (lanes + anchors within 500 m, main-road distance) | 35% | 25% |
| Catchment survey (households estimate, affluence) | – | 20% |
| Site suitability (area, frontage, floor, parking, power) | 25% | 20% |
| Rent vs MOCK benchmark | 15% | 15% |
| Competition & network fit | 25% | 20% |

Recommendation: **REJECT (suggested)** on hard blockers (<700 m from a Savomart, <800 sq ft, <10 ft frontage, basement); **PROCEED** at ≥68 with no data gaps; otherwise **REVIEW**. It's a suggestion: the manager decides, with a reason recorded.

**When new data arrives** (corrected pin/rent, a completed catchment study) a new *versioned* evaluation is created and the UI shows the score change and its cause.

## 9. Where AI is used, and how it's kept honest

* The LLM **never computes anything**. Code builds a JSON fact sheet (score, breakdown inputs, counts, hotspots); the LLM is asked only to *explain* it for a BD manager.
* **Grounding guard** (`services/llm.py::check_grounding`): every number in the LLM's text must match a number in the fact sheet (±2%, or a m↔km conversion). Small counts ≤10 are allowed. **Any unknown number → the text is rejected** and a deterministic template summary is shown instead. The UI badge says which one you're reading ("AI-written · numbers verified" vs "Rule-based summary"), and a rejected draft's offending numbers are shown.
* Provider is configuration only (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`); Groq / Gemini / OpenAI / OpenRouter / Ollama all work. Without one, the app is fully functional.
* Provider failure/timeouts degrade to the template, never to an error.

## 10. Catchment design decisions (M3)

* **Scope.** Property → all res-9 hexes whose centre is within the radius (default 1 km). Area → the res-9 children of the report's cells.
* **Fair, non-overlapping split.** Each lane belongs to exactly one hex (its midpoint) and each hex to exactly one unit, so overlap is impossible by construction. Hexes are swept by angle around the centre and cut where cumulative lane-length reaches k/N of the total. Units come out as contiguous "pie slices" with similar walking load. Suggested N ≈ total lane-km / 5 km (≈ one surveyor-day). The manager previews, adjusts N, confirms; re-splitting is blocked once data has been captured.
* **What's captured per lane:** households (doors + flats), building mix, apartment units, affluence 1–5 with visual cues, kiranas, organised store seen, footfall, lane condition, vehicle access, new construction, notes; or **skip** with a reason (no access / doesn't exist / unsafe), which also flags OSM errors.
* **Roll-up:** households estimate = households observed per surveyed lane-km × total lane-km in scope; affluence is household-weighted; plus building mix, apartment share, footfall, kiranas, organised stores seen. Interim roll-ups are allowed.
* **Reuse ("close enough & fresh enough"):** a hex counts as covered if ≥70% of its lane length has a survey record from the last **180 days** (from *any* earlier study, matched by OSM lane id). If covered lane-length ≥ **80%** of the new scope → no field work, status *reused*, insights built immediately. Otherwise only uncovered hexes are sent to the field and covered ones are merged in at roll-up. Thresholds are config (`CATCHMENT_FRESH_DAYS`, `CATCHMENT_REUSE_COVERAGE`).
* **Weak network:** every lane form autosaves a draft on each keystroke; "Save" writes to a local outbox with a client-generated UUID; the outbox syncs on reconnect, every 20 s, or on tap. The server upserts by `client_id` inside a savepoint, so a retried batch never double-counts. Units are pre-downloaded when the executive opens "My work", so they open with no signal. Server-side validation rejects impossible values (e.g. households > 3000) and the app surfaces rejected items.

## 11. Pipeline design (M2)

`NEW (auto-evaluated) → SHORTLISTED → SITE_VISIT (exec: visit + owner docs) → CATCHMENT_STUDY → NEGOTIATION → APPROVED`, with `ON_HOLD` and `REJECTED` side states (reason required; rejected can be re-opened with a reason). Requesting a catchment study moves a shortlisted/site-visit property into `CATCHMENT_STUDY` automatically. Every move, comment, data fix and evaluation is in `property_event` and notifies the right person.

**Bad field input:** pin outside Chennai → rejected; pin >150 m from the phone's GPS → flagged (high if >500 m); GPS accuracy >50 m → flagged; duplicate within 60 m → blocked with links to the existing property unless the executive confirms it's a different unit (then flagged); rent missing → allowed, flagged, commercial factor held at 40; rent ₹/sq ft outside 10–600 → "likely a typo" flag. Fixing the data clears the flag and re-evaluates.

## 12. Tech choices

| Choice | Why |
|---|---|
| FastAPI + SQLAlchemy 2 + GeoAlchemy2 | typed request validation (pydantic), simple dependency-based role checks, first-class PostGIS columns |
| PostgreSQL + PostGIS | the problem is spatial: containment, buffers, clipped lengths, KNN. Free on Render/Neon. |
| H3 (`h3`, `h3-js`) | uniform hex grid for selection, ranking, partitioning and reuse |
| Shapely | hex unions → boundaries, geometry repair in ingestion |
| httpx | sync HTTP with timeouts for Overpass/Nominatim/Stores/LLM |
| React + Vite + react-router | fast builds, simple SPA |
| Leaflet + react-leaflet + OSM tiles | free, no API key, canvas renderer handles thousands of hexes |
| No UI kit | small custom CSS in Savomart purple `#782B90` / yellow `#FFF200`, mobile-first for field personas |

## 13. Trade-offs and known issues

* **I could not exercise the live public APIs from my build sandbox** (outbound network was restricted). The Overpass/Nominatim/Stores code paths are written defensively (mirrors, retries/back-off, timeouts, caching, tolerant parsing, clear failure messages with Retry), and the whole loop is tested end to end against the synthetic generator, but the first real run is the real test. If the Stores API's JSON doesn't contain obvious lat/lng keys, adjust `LAT_KEYS`/`LON_KEYS` in `services/stores.py`.
* **People counts:** no ward-level Census layer ships with the repo (licence/format varies); OSM buildings and lane density are used as proxies until `ingest_census_wards.py` is run. The UI says so.
* **OSM completeness:** kiranas and buildings are under-mapped in parts of Chennai, so absolute counts are low-biased. Scores compare areas against each other more reliably than they describe absolutes.
* **Rent benchmark is MOCK.**
* **Jobs are in-process threads.** Fine for one instance; multi-instance production would use a queue (RQ/Celery/Arq) and a worker. Interrupted jobs are recoverable via Retry.
* **Auth is a role switcher** by design (brief). `auth.current_user` is the single seam to swap in OIDC/JWT.
* **Schema via `create_all`**, no Alembic migrations yet.
* Photos stored in Postgres (simple, durable on free hosts); object storage (S3/R2) would be better at scale.
* Onboarding works on a phone and autosaves, but submitting needs signal (survey capture is fully offline).

**With more time:** Census ward + OGD pincode layers loaded by default; travel-time catchments via OSRM isochrones instead of radii; a conversational analyst over reports/properties/surveys (same grounding guard); calibrate weights against existing Savomart store performance; push notifications; PWA install + service worker for full offline shell; Alembic.

## 14. How I used AI tools

Built with **Claude (Anthropic)** as a pair-programmer in a single long session: I gave it the brief; it proposed the architecture and data model and wrote most of the code, scoring curves, tests and this README; I reviewed design decisions, ran and tested the app, and deployed it. The transcript is exported in [`/ai-sessions`](ai-sessions/). Inside the product, the optional LLM only narrates pre-computed facts and is checked by the grounding guard (§9).

## 15. Repository layout

```
backend/
  app/main.py             app, seed, restart recovery, SPA serving
  app/models.py           schema (PostGIS + JSONB)
  app/routers/            areas · properties (+scout tasks, pipeline) · catchments (+field sync) · meta
  app/services/           osm · stores · geo · scoring · analysis · property_eval · survey · llm · jobs
  scripts/                ingest_pincodes · ingest_census_wards · warm_cache
  tests/                  unit tests + full M1→M3 API flow
frontend/src/
  pages/                  AreaExplorer · AreaReport · Compare · ScoutTasks · Pipeline · PropertyDetail
                          ExecTasks · Onboard · MyProperties · SurveyRequests · CatchmentDetail · FieldUnits · FieldUnit
  offline.js              outbox, drafts, unit cache
Dockerfile · render.yaml · docker-compose.yml · .github/workflows/ci.yml
```
