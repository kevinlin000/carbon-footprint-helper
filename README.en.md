# Carbon Footprint Helper

[繁體中文](README.md) · **English**

> Estimate the carbon footprint of a recipe. The system crawls Taiwanese
> recipe sites, normalizes messy ingredient data, and matches it against
> carbon-emission reference databases through a containerized, scheduled
> data pipeline.

**Tech**: Python · Scrapy · Apache Airflow · Apache Kafka · MySQL ·
Docker Compose · Google Cloud (Compute Engine, GCS, Secret Manager) · Gemini API

---

## Highlights

This project is positioned as an **LLM-augmented data pipeline** — the point is
not "build a chatbot" but to use an LLM as a data-cleaning step inside ETL,
performing entity normalization over ~250k ingredient rows, **and to quantify
the resulting data quality with a reproducible offline evaluation.**

- **End-to-end data pipeline** — source crawling → Kafka → staged data → ETL → MySQL warehouse → GCS → application, fully orchestrated by Airflow with date-based backfill.
- **Cost-aware LLM integration** — a three-tier fallback plus a self-learning cache reduces LLM spend to only the unseen cases.
- **Measurable data quality** — an offline eval harness reports coverage / accuracy / MAE against a hand-labeled golden set, turning "roughly accurate" into concrete numbers (see below).
- **Testable core logic** — pure logic and LLM schema validation are isolated into dependency-free modules with 24 unit tests.

This is a multi-person data-engineering project; this repository is the version
I (Lin Ting-Wei) maintain, focused on the crawler and data-normalization
modules I designed and built.

---

## Architecture

```mermaid
flowchart LR
    subgraph SRC[Sources]
        A1[Recipe sites<br/>Ytower / iCook]
        A2[Carbon DBs<br/>MoEnv / MyEmissions / CarbonCloud]
    end

    subgraph GCP[GCP VM · Docker Compose]
        K[(Kafka)]
        ING[ingest<br/>staged data]
        ETL1[ETL<br/>clean / normalize]
        DB[(MySQL<br/>data warehouse)]
        ETL2[ETL<br/>export]
        GCS[(GCS)]
        AF[Airflow<br/>schedule / monitor]
    end

    APP[Application]

    A1 --> CR[Crawlers] --> K --> ING --> ETL1 --> DB --> ETL2 --> GCS --> APP
    A2 --> CR
    AF -. schedule .-> CR
    AF -. schedule .-> ING
    AF -. schedule .-> ETL1
    AF -. schedule .-> ETL2
```

Data flow: `Source → Kafka (exchange layer) → staged data → ETL → MySQL
(normalized warehouse) → GCS → App`. Services run on a GCP VM via Docker
Compose; secrets are injected from Secret Manager.

### Data model

The warehouse uses three layers:

| Layer | Tables |
|---|---|
| Core business | `recipe`, `recipe_ingredient` |
| Normalization bridge | `ingredient_normalize`, `unit_normalize` |
| Reference data | `carbon_emission` |

Every table carries a `status ENUM(pending, running, done, error, manual)` so ETL
tasks are re-runnable and any stuck record is traceable.

---

## Modules I built

| Module | Path | Summary |
|---|---|---|
| Ytower crawler | `src/kevin_ytower_crawler/` | Scrapy spider, asynchronous site-wide crawl; AutoThrottle for rate control |
| Ingredient-name normalization | `src/kevin_initial_data/`, `src/kevin_food_unit_normalization/` | regex cleanup of structural noise + Gemini semantic classification → unique ingredient ID |
| Ingredient-unit normalization | `src/kevin_food_unit_normalization/` | rule table + LLM cache to convert non-standard units into grams |

Other modules (iCook crawler & Kafka streaming, MySQL ETL & carbon matching,
Airflow / Docker / GCP environment) were built by collaborators.

---

## Highlight: cost-aware LLM integration

Recipe units are semantically vague ("1 tbsp", "a pinch", "1 banana") and cannot
be converted to grams directly; calling an LLM for every row is slow and
expensive. The design uses a three-tier fallback and persists AI results as a
cache:

```text
parse_weight(raw, unit)            safe quantity parsing ('1/2' via Fraction, never eval)
        │
compute_grams(name, unit, weight)  fixed priority; compute locally before calling AI:
  1. ingredient-specific rule (longest-suffix match)
  2. standard mass unit (g / kg / tael …)
  3. AI-learned (name, unit) → cache lookup (zero cost, zero latency)
  4. generic volume approximation (tbsp → ml)
        │
  call Gemini only when all miss; write the result back to
  unit_mapping_db.csv so the next occurrence is a cache hit
```

Design considerations:

- **Cost control** — a cache hit is free; only unknown combinations incur a paid LLM call.
- **Self-learning** — the longer it runs, the more complete the local table, the higher the hit rate, the lower the cost.
- **Structured output validation** — LLM responses are validated against a Pydantic schema (`g_per_unit >= 0`, etc.); malformed or hallucinated output is rejected at the boundary so it never poisons the cache.
- **Observability** — the pipeline prints the per-tier resolution breakdown and "LLM calls saved by cache" on completion.

### Data-quality evaluation (offline eval harness)

"Used an LLM" does not mean "the data is correct." A hand-labeled golden set
drives an **offline evaluation** (no live LLM call — reproducible and
CI-friendly) that turns data quality into measurable metrics:

```text
$ python3 eval_normalizer.py
  golden samples      : 56
  coverage            : 100.0%   (56/56)
  accuracy (±25%)     : 82.1%    of covered
  MAE                 : 9.97 g   (covered only)
  resolution method   : ai_cache 23 · specific_rule 14 · standard_unit 12 · volume_approx 7
  API calls served from cache : 23
```

This makes "normalization is roughly accurate" verifiable, and enables
before/after comparison when rules change or the model is swapped.
See [`eval_normalizer.py`](src/kevin_food_unit_normalization/eval_normalizer.py)
and [`eval/golden_units.csv`](src/kevin_food_unit_normalization/eval/golden_units.csv).

Code: [`normalizer_rules.py`](src/kevin_food_unit_normalization/normalizer_rules.py)
(pure logic), [`schemas.py`](src/kevin_food_unit_normalization/schemas.py)
(LLM output validation), and [`main.py`](src/kevin_food_unit_normalization/main.py)
(I/O + AI orchestration).

### Two-stage AI: qualify first, then quantify

1. **Name normalization (qualify)** — cleaned text goes to Gemini to decide *what* the ingredient is, mapped to a unique standard ID.
2. **Unit normalization (quantify)** — then estimate *how many grams* the quantity is.

Establishing "what it is" before computing "how much" prevents applying a
quantity to the wrong ingredient.

---

## Dataset

- Ytower: ~**10,000** recipes, ~**250,000** ingredient lines.
- The integrated table holds ~**240,000** rows, of which ~**160,000 (≈ 70%)** were successfully matched to a carbon-emission factor.
- The unmatched ~30% is mostly ingredient names that cannot be mapped to the carbon databases — the main downstream quality bottleneck.

> Figures are order-of-magnitude estimates, not exact counts.

---

## Limitations & future work

Knowing where a system falls short matters more than pretending it is perfect:

- **Kafka is over-engineered for this context** — a single VM with daily batches can be wired directly via Airflow; single-node Kafka offers no real high availability. A redo would start with a queue table / direct connection and introduce Kafka only once there are multiple consumers or real-time needs.
- **Carbon matching uses lexical similarity** (difflib) — "beef" and "beef soup" are textually close but have very different footprints. This should move to Chinese semantic embeddings or BM25, with a confidence score flagging low-confidence matches as untrusted.
- **Vague units are hand-tuned estimates** — "a pinch" = 0.5 g, "a handful" = 30 g, etc. are not measured. The error is now quantified via the golden set (see eval harness); the next step is to expand the golden set and recalibrate rules where MAE is high.
- **Government API SSL handling** — the original code bypassed certificate errors with `verify=False`, which disables verification rather than solving it; the correct fix is a complete CA chain or a mounted certificate.
- **No data-quality monitoring** — the daily crawler has no anomaly alerts (sudden row-count drops / abnormal null rates); a validation task should be added to the DAG.

---

## Run locally

```shell
# Ytower crawler (outputs CSV)
poetry run python3 src/kevin_ytower_crawler/main.py

# Ingredient-unit normalization (adds Normalized_Weight_g)
export GEMINI_API_KEY=<your key>          # keys via env only, never in source
poetry run python3 src/kevin_food_unit_normalization/main.py \
    --input <input.csv> --topic <kafka_topic> --source ytower
```

### Tests & evaluation

```shell
cd src/kevin_food_unit_normalization
python3 -m pytest -q          # 24 tests: rule logic + LLM schema validation + eval harness
python3 eval_normalizer.py    # offline data-quality evaluation (no LLM call, CI-friendly)
```

---

## Deployment

Services are deployed on a GCP VM (2 vCPU / 8 GB) via Docker Compose.
All secrets are injected through environment variables / Secret Manager and are
**never committed to source**.

```shell
export MY_GOOGLE_TRANS_API_KEY=<key>
export MY_GEMINI_API_KEY=<key>
export MYSQL_PASSWORD=<password>
export AIRFLOW_PASSWORD=<password>

# build the airflow-python image
docker build -f service/mysql_etl/airflow.Dockerfile -t py_airflow:latest . \
    --build-arg AIRFLOW_PASSWORD=$AIRFLOW_PASSWORD

# start kafka, then mysql + airflow-python
docker compose -f src/gina_icook_crawler/kafka/docker-compose.yml up -d
docker compose -f service/mysql_etl/docker-compose.yaml up -d --build

# attach py_airflow to the kafka network (hostname = container name: kafka-server)
docker network connect kafka_kafka-net py_airflow
```

The VM startup script installs Docker, clones the project, fetches secrets from
Secret Manager, and runs `docker compose up`. To update: ssh into the VM,
`git pull`, and restart the containers.

---

## Repository layout

```text
airflow/dags/                       Airflow DAGs (crawler / ingest / ETL scheduling)
service/mysql_etl/                  docker-compose / Dockerfile (mysql + airflow)
src/
  kevin_ytower_crawler/             Ytower Scrapy crawler
  kevin_food_unit_normalization/    unit normalization + LLM cache + tests
  kevin_initial_data/               ingredient-name cleanup scripts
  gina_icook_crawler/               iCook crawler + Kafka + Mongo consumer
  cwyeh_mysql_etl/                  MySQL ETL utils + carbon fuzzy matching
  cwyeh_coemission/                 CarbonCloud / MyEmissions crawlers
  rose_ciemission/                  MoEnv carbon-footprint API
```
