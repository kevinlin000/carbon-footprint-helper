# 餵食碳排小幫手 · Carbon Footprint Helper

**繁體中文** · [English](README.en.md)

> 估算一道食譜的碳足跡。爬取台灣食譜網站的食材資料，對應到碳排係數資料庫，
> 透過一條容器化、可排程的資料管線自動計算每道菜的碳排放。

A data pipeline that estimates the carbon footprint of recipes by crawling
Taiwanese recipe sites, normalizing messy ingredient data, and matching it
against carbon-emission reference databases.

**Tech**: Python · Scrapy · Apache Airflow · Apache Kafka · MySQL ·
Docker Compose · Google Cloud (Compute Engine, GCS, Secret Manager) · Gemini API

---

## Highlights

本專案的定位是 **LLM 輔助的資料管線（LLM-augmented data pipeline）** —— 重點不在「做一個聊天機器人」，
而是把 LLM 當成 ETL 中的資料清洗工具，對 25 萬行食材做實體正規化，**並用可重現的離線評估去量化它產出的資料品質**。

- **端到端資料管線**：來源爬取 → Kafka → staged data → ETL → MySQL 倉儲 → GCS → 應用，全程由 Airflow 排程、支援日期 backfill。
- **成本感知的 LLM 整合**：三層 fallback + 自我學習 cache，把每筆都打 LLM 的成本降到只在「沒見過的組合」才付費。
- **資料品質可量化**：離線 eval harness 對手標 golden set 量測 coverage / accuracy / MAE，把「還算準」變成具體數字（見下方）。
- **可測試的核心邏輯**：純邏輯與 LLM schema 驗證抽離為無外部依賴模組，24 個單元測試。

這是一個多人協作的資料工程專案；本 repository 是我（林庭蔚）維護的版本，聚焦於我設計與實作的爬蟲與資料正規化模組。

---

## Architecture

```mermaid
flowchart LR
    subgraph SRC[Sources]
        A1[食譜網<br/>楊桃 / iCook]
        A2[碳排網<br/>環境部 / MyEmissions / CarbonCloud]
    end

    subgraph GCP[GCP VM · Docker Compose]
        K[(Kafka)]
        ING[ingest<br/>staged data]
        ETL1[ETL<br/>清理 / 正規化]
        DB[(MySQL<br/>data warehouse)]
        ETL2[ETL<br/>匯出]
        GCS[(GCS)]
        AF[Airflow<br/>排程 / 監控]
    end

    APP[Application]

    A1 --> CR[Crawlers] --> K --> ING --> ETL1 --> DB --> ETL2 --> GCS --> APP
    A2 --> CR
    AF -. schedule .-> CR
    AF -. schedule .-> ING
    AF -. schedule .-> ETL1
    AF -. schedule .-> ETL2
```

資料分層：`Source → Kafka（資料交換層）→ staged data → ETL → MySQL（正規化倉儲）→ GCS → App`。
服務以 Docker Compose 部署於 GCP VM，金鑰由 Secret Manager 注入。

### Data model

倉儲採三層設計：

| Layer | Tables |
|---|---|
| Core business | `recipe`, `recipe_ingredient` |
| Normalization bridge | `ingredient_normalize`, `unit_normalize` |
| Reference data | `carbon_emission` |

每張表帶 `status ENUM(pending, running, done, error, manual)`，讓 ETL 任務可重跑、可追蹤卡關的紀錄。

---

## 我的模組 (Modules I built)

| Module | Path | Summary |
|---|---|---|
| 楊桃美食網爬蟲 | `src/kevin_ytower_crawler/` | Scrapy spider，非同步全站抓取；AutoThrottle 控速 |
| 食材名稱正規化 | `src/kevin_initial_data/`, `src/kevin_food_unit_normalization/` | regex 清洗結構性雜訊 + Gemini 語意歸類 → 唯一食材 ID |
| 食材單位正規化 | `src/kevin_food_unit_normalization/` | 規則庫 + LLM cache，將非標準單位換算為公克 |

其餘模組（iCook 爬蟲與 Kafka 串流、MySQL ETL 與碳排比對、Airflow / Docker / GCP 環境）由協作者負責。

---

## 技術亮點：成本感知的 LLM 整合

食材單位充滿語意模糊性（「1 大匙」「少許」「1 條香蕉」），無法直接換算成公克；
而逐筆呼叫 LLM 既慢又貴。設計上採三層 fallback，並讓 AI 的結果落地成 cache：

```text
parse_weight(raw, unit)            數量安全解析（'1/2' 用 Fraction，不用 eval）
        │
compute_grams(name, unit, weight)  固定優先序，能本地算就不打 AI：
  1. 食材專屬規則（最長後綴匹配）
  2. 標準質量單位（g / kg / 兩 …）
  3. AI 已學過的 (name, unit) → 查 cache（0 成本、0 延遲）
  4. 容積單位近似（大匙 → ml）
        │
  全部 miss 才呼叫 Gemini；結果寫回 unit_mapping_db.csv，下次直接命中
```

設計考量：

- **成本控制** — cache 命中即免費；只有未知組合才付費呼叫 LLM。
- **自我學習** — 跑越久，本地對照表越完整，命中率越高、花費越低。
- **結構化輸出驗證** — LLM 回應以 Pydantic schema 驗證（`g_per_unit ≥ 0` 等），格式錯誤或幻覺直接在邊界拒絕，不讓壞值污染 cache。
- **可觀測** — pipeline 結束印出各層命中分布與「cache 省下的 AI 呼叫數」。

程式：[`normalizer_rules.py`](src/kevin_food_unit_normalization/normalizer_rules.py)（純邏輯）、
[`schemas.py`](src/kevin_food_unit_normalization/schemas.py)（LLM 輸出驗證）、
[`main.py`](src/kevin_food_unit_normalization/main.py)（I/O 與 AI 編排）。

### 資料品質評估 (offline eval harness)

「用了 LLM」不等於「資料是對的」。本專案用一組手標 golden set 做**離線評估**（不呼叫線上 LLM，
可重現、可進 CI），把資料品質變成可量化指標：

```text
$ python3 eval_normalizer.py
  golden samples      : 56
  coverage            : 100.0%   (56/56)
  accuracy (±25%)     : 82.1%    of covered
  MAE                 : 9.97 g   (covered only)
  resolution method   : ai_cache 23 · specific_rule 14 · standard_unit 12 · volume_approx 7
  API calls served from cache : 23
```

這讓「正規化還算準」變成可被檢驗的數字，也能在改規則 / 換模型時做前後比較。
程式：[`eval_normalizer.py`](src/kevin_food_unit_normalization/eval_normalizer.py)、
golden set：[`eval/golden_units.csv`](src/kevin_food_unit_normalization/eval/golden_units.csv)。

### 兩階段 AI：先定性、再定量

1. **名稱正規化（定性）** — 清洗後交給 Gemini 判斷「這是什麼食材」，歸到唯一標準 ID。
2. **單位正規化（定量）** — 再估算「這個份量是幾公克」。

先確定「是誰」才算「多少」，避免把份量套用到錯誤食材上。

---

## Dataset

- 楊桃美食網：約 **1 萬篇** 食譜、約 **25 萬行** 食材明細。
- 整合後資料表約 **24 萬筆**，其中約 **16 萬筆（≈ 70%）** 成功對應碳排係數。
- 未對應的 ~30% 主因為食材名稱無法對上碳排資料庫，是後續最主要的品質瓶頸。

> 上述為量級估計，非精算值。

---

## Limitations & future work

知道系統哪裡不足，比假裝它完美更重要：

- **Kafka 為此情境的過度設計** — 單台 VM、每日批次的場景以 Airflow 直接串接即可；單機 Kafka 並無真正高可用。重做會先用 queue table / 直連，待確有多 consumer 或即時需求再導入。
- **碳排比對採字面相似度**（difflib）— 「牛肉」與「牛肉湯」字面接近但碳排差異大。應改用中文語意向量或 BM25，並對匹配加上信心分數，低分標記為不可信。
- **模糊單位為經驗估計值** — 少許 = 0.5 g、把 = 30 g 等非量測值。已用 golden set 量化誤差（見 eval harness）；下一步是擴大 golden set 並針對 MAE 偏高的單位校正規則。
- **政府 API 的 SSL 處理** — 原始程式以 `verify=False` 繞過憑證錯誤；那是停用驗證而非解決，正解應帶入完整 CA 鏈或掛載憑證。
- **缺資料品質監控** — 每日爬蟲無異常告警（筆數驟降 / null 率異常），應於 DAG 加入驗證 task。

---

## Run locally

```shell
# 楊桃爬蟲（輸出 CSV）
poetry run python3 src/kevin_ytower_crawler/main.py

# 食材單位正規化（補上 Normalized_Weight_g）
export GEMINI_API_KEY=<your key>          # 金鑰一律走環境變數，不寫進原始碼
poetry run python3 src/kevin_food_unit_normalization/main.py \
    --input <input.csv> --topic <kafka_topic> --source ytower
```

### Tests & evaluation

```shell
cd src/kevin_food_unit_normalization
python3 -m pytest -q                # 24 tests：規則邏輯 + LLM schema 驗證 + eval harness
python3 eval_normalizer.py          # 離線資料品質評估（不呼叫 LLM、可進 CI）
```

---

## 環境變數設定

密碼、連線 URI、API key、token 一律由環境變數提供；缺少必要值時程式直接失敗。複製範本到本機後填入實際值，`.env` 不得提交：

```shell
cp .env.example .env
# 編輯 .env，填入實際值
set -a
. ./.env
set +a
```

四個 MySQL 腳本需要 `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE`；Mongo consumer 需要 `MONGO_URI`；Jupyter image 需要 `JUPYTER_TOKEN`。API 與 Airflow 服務依使用情境需要 `GEMINI_API_KEY`、`MY_GOOGLE_TRANS_API_KEY`、`MY_GEMINI_API_KEY`、`AIRFLOW_PASSWORD`。

Mongo Compose 透過 service `env_file` 讀取 repo root 的 `.env`，啟動前須填 `MONGO_INITDB_ROOT_USERNAME`、`MONGO_INITDB_ROOT_PASSWORD`：

```shell
docker compose -f src/gina_icook_crawler/mongodb/docker-compose.yml up -d
```

`MONGO_URI` 中的帳號與密碼必須和 Mongo root 設定一致。

---

## Deployment

服務以 Docker Compose 部署於 GCP VM（2 vCPU / 8 GB）。
所有機密透過環境變數 / Secret Manager 注入，**不寫入原始碼**。

```shell
set -a
. ./.env
set +a

# build airflow-python image
docker build -f service/mysql_etl/airflow.Dockerfile -t py_airflow:latest . \
    --build-arg AIRFLOW_PASSWORD=$AIRFLOW_PASSWORD

# start kafka, then mysql + airflow-python
docker compose -f src/gina_icook_crawler/kafka/docker-compose.yml up -d
docker compose -f service/mysql_etl/docker-compose.yaml up -d --build

# attach py_airflow to kafka network (hostname = container name: kafka-server)
docker network connect kafka_kafka-net py_airflow
```

VM startup script 會：安裝 Docker → clone 專案 → 由 Secret Manager 取得金鑰 →
`docker compose up` 啟動所有容器。更新時 ssh 進 VM `git pull` 後重啟容器。

---

## Repository layout

```text
airflow/dags/                       Airflow DAGs（爬蟲 / ingest / ETL 排程）
service/mysql_etl/                  docker-compose / Dockerfile（mysql + airflow）
src/
  kevin_ytower_crawler/             楊桃 Scrapy 爬蟲
  kevin_food_unit_normalization/    單位正規化 + LLM cache + tests
  kevin_initial_data/               食材名稱清洗腳本
  gina_icook_crawler/               iCook 爬蟲 + Kafka + Mongo consumer
  cwyeh_mysql_etl/                  MySQL ETL utils + 碳排模糊比對
  cwyeh_coemission/                 CarbonCloud / MyEmissions 爬蟲
  rose_ciemission/                  環境部碳足跡 API
```
