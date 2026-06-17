# 餵食碳排小幫手 — Carbon Footprint Helper

把「看不見的飲食碳排」變成看得見的數字。系統爬取台灣食譜網（楊桃美食網、iCook 愛料理），
將食材對應到碳排係數資料庫（環境部、MyEmissions、CarbonCloud），自動估算每道食譜的碳足跡。

這是「緯育 TibaMe 雲端資料工程師養成班」結訓專題（TJR103 第三組）。本 repo 為我（林庭蔚）
整理後的個人版本，著重在我負責的爬蟲與資料正規化模組，並補上測試、文件與工程反思。

---

## 為什麼這個專題值得看

不是因為它「功能多」，而是因為它把一條 **端到端的資料管線真的部署起來**，並且我能誠實說清楚
每個技術選擇的取捨（包含哪些是過度設計）。對後端 / AI 應用而言，最可重用的是其中
**成本感知的 LLM 整合** 設計（見下方技術亮點）。

---

## 系統架構

```mermaid
flowchart LR
    subgraph SRC[資料來源]
        A1[食譜網<br/>楊桃 / iCook]
        A2[碳排網<br/>環境部 / MyEmissions / CarbonCloud]
    end

    subgraph GCP[GCP VM · Docker Compose]
        K[(Kafka)]
        ING[ingest<br/>staged data]
        ETL1[ETL 清理 / 正規化]
        DB[(MySQL<br/>data warehouse)]
        ETL2[ETL 匯出]
        GCS[(GCS)]
        AF[Airflow 排程 / 監控]
    end

    APP[Application]

    A1 --> CR[Crawlers] --> K --> ING --> ETL1 --> DB --> ETL2 --> GCS --> APP
    A2 --> CR
    AF -.排程.-> CR
    AF -.排程.-> ING
    AF -.排程.-> ETL1
    AF -.排程.-> ETL2
```

**技術棧**：Python · Scrapy · Apache Airflow · Apache Kafka · MySQL · Docker / Docker Compose ·
Google Cloud (Compute Engine VM, GCS, Secret Manager) · Google Gemini API

**設計分層**：Source → Kafka（資料交換層）→ staged data → ETL → MySQL（倉儲，正規化分層）→ GCS → App。
批次任務全部由 Airflow DAG 排程，支援指定日期 backfill。

---

## 我負責的部分（個人貢獻）

| 模組 | 路徑 | 內容 |
|---|---|---|
| 楊桃美食網爬蟲 | `src/kevin_ytower_crawler/` | Scrapy spider，非同步抓取全站食譜；AutoThrottle 控速降低伺服器負擔 |
| 食材名稱正規化 | `src/kevin_initial_data/`、`src/kevin_food_unit_normalization/` | regex 清洗結構性雜訊 + Gemini 語意歸類，把「A. 乾香菇(3朵)」歸到唯一食材 ID |
| 食材單位正規化 | `src/kevin_food_unit_normalization/` | 規則庫 + Gemini，把「1 大匙 / 少許 / 1 條」換算成標準公克數 |

> 團隊其他成員負責：iCook 爬蟲與 Kafka 串流、MySQL ETL 與碳排模糊比對、Airflow/Docker/GCP 環境與部署、
> 網頁視覺化。碳排比對（difflib `SequenceMatcher` 取前 3 相似平均）由隊友實作。

---

## 技術亮點：成本感知的 LLM 整合（先查表 → 問 AI → 寫回 cache）

食材單位充滿語意模糊性（「1 大匙」「少許」「1 條香蕉」），無法直接計算公克數。
直接每筆都打 LLM 既慢又貴。設計上採三層 fallback + 自我學習 cache：

```
parse_weight(raw, unit)          # 安全解析數量（'1/2' 用 Fraction，不用 eval）
        │
compute_grams(name, unit, w)     # 固定優先序，能本地算就不打 AI
  1. 食材專屬規則（最長後綴匹配）
  2. 標準質量單位（g / kg / 兩 …）
  3. AI 已學過的 (name, unit) → 直接查 cache
  4. 容積單位近似（大匙 → ml）
        │
  全部 miss 才呼叫 Gemini，結果寫回 unit_mapping_db.csv（下次命中）
```

**工程重點**（這些是面試可談的點）：
- **成本控制**：cache 命中即 0 成本、0 延遲；只有沒見過的組合才付費呼叫 LLM。
- **自我學習**：AI 算過的結果落地成本地對照表，跑越久命中率越高、越省。
- **韌性**：LLM 呼叫含 retry／JSON 容錯解析；Kafka 連不上時退化成「只計算不傳送」。
- **可測性**：純轉換邏輯抽到 `normalizer_rules.py`，不依賴 pandas/genai/kafka，可單獨測試。

對應程式碼：`src/kevin_food_unit_normalization/normalizer_rules.py`（純邏輯）、
`main.py`（I/O + AI 編排）。

### 兩階段 AI：先定性、再定量
1. **名稱正規化（定性）**：清洗 + Gemini 判斷「這是什麼食材」→ 唯一標準 ID。
2. **單位正規化（定量）**：再估算「這個份量是幾公克」。
先確定「是誰」才算「多少」，避免把份量套到錯的食材上。

---

## 專案數據（誠實版）

- 楊桃美食網：約 **1 萬篇** 食譜、約 **25 萬行** 食材明細。
- 整合後資料表約 **24 萬筆**，其中約 **16 萬筆（≈ 70%）** 成功對應到碳排係數。
- 未對上的 ~30% 主因：食材名稱對不到碳排資料庫 → 是後續最該補的品質瓶頸。

> 註：上述為估計量級，非精算值。模糊單位（少許／適量／把）使用經驗估計值，屬已知誤差來源（見下）。

---

## 限制與反思（如果重做我會怎麼改）

誠實列出，因為知道一個系統哪裡不夠好，比假裝它完美更重要：

- **Kafka 在此屬過度設計**：單台 VM、每日批次的場景，用 Airflow 直接串接即可，不需要訊息佇列；
  單機上的 Kafka 也沒有真正的高可用。當初加入主要是為了練習。重做會先用 queue table / 直連，
  確定有多 consumer 或即時需求再上 Kafka。
- **碳排匹配用字面相似度**（difflib）：「牛肉」與「牛肉湯」字面接近但碳排差很多。
  應改用中文語意向量（embedding）或 BM25，並對匹配加上信心分數，低分標記為不可信。
- **模糊單位是硬編估計值**：少許 = 0.5 g、把 = 30 g 等是經驗值，不是量測值。
  應建立人工標註的 ground truth，量化 MAE，把「精確」變成可驗證的誤差。
- **政府 API 的 SSL**：原始程式用 `verify=False` 繞過憑證錯誤——那是停用安全驗證、不是解決。
  正解應帶入完整 CA 鏈（certifi）或掛載政府憑證。
- **缺少資料品質監控**：每日爬蟲沒有異常告警（筆數驟降 / null 率異常）。應加驗證 task。

---

## 本地執行

```shell
# 1) 楊桃爬蟲（輸出 CSV 至 src/kevin_ytower_crawler/ytower_csv_output/）
poetry run python3 src/kevin_ytower_crawler/main.py

# 2) 食材單位正規化（讀上一步的 CSV，補上 Normalized_Weight_g）
export GEMINI_API_KEY=你的金鑰          # 不要把金鑰寫進原始碼
poetry run python3 src/kevin_food_unit_normalization/main.py \
    --input <輸入CSV> --topic <kafka_topic> --source ytower
```

### 測試

```shell
cd src/kevin_food_unit_normalization
python3 -m pytest -q            # 需要 pytest
# 或免安裝：
python3 test_normalizer_rules.py
```

---

## 容器與雲端部署（團隊環境）

> 機密一律透過環境變數 / GCP Secret Manager 注入，**禁止寫進原始碼**。

```shell
# 設定金鑰（測試用；正式環境由 Secret Manager 取得）
export MY_GOOGLE_TRANS_API_KEY={your key}
export MY_GEMINI_API_KEY={your key}
export MYSQL_PASSWORD={psd}
export AIRFLOW_PASSWORD={psd}

# 建立 airflow-python image
docker build -f service/mysql_etl/airflow.Dockerfile -t py_airflow:latest . \
    --build-arg AIRFLOW_PASSWORD=$AIRFLOW_PASSWORD

# 啟動 kafka
docker compose -f src/gina_icook_crawler/kafka/docker-compose.yml up -d

# 啟動 mysql + airflow-python
docker compose -f service/mysql_etl/docker-compose.yaml up -d --build

# 把 py_airflow 接入 kafka 網路（hostname = container name: kafka-server）
docker network connect kafka_kafka-net py_airflow
```

GCP VM（2 vCPU / 8G RAM）開機 startup script 會：安裝 docker → clone 專案 →
由 Secret Manager 取得金鑰 → `docker compose up` 啟動所有容器。更新時 ssh 進 VM `git pull` 後重啟容器。

---

## 專案結構

```
airflow/dags/        Airflow DAG（爬蟲、ingest、ETL 排程）
service/mysql_etl/   docker-compose / Dockerfile（mysql + airflow 環境）
src/
  kevin_ytower_crawler/          楊桃 Scrapy 爬蟲（個人）
  kevin_food_unit_normalization/ 單位正規化 + LLM cache（個人）
  kevin_initial_data/            食材名稱清洗腳本（個人）
  gina_icook_crawler/            iCook 爬蟲 + Kafka + Mongo consumer
  cwyeh_mysql_etl/               MySQL ETL utils + 碳排模糊比對
  cwyeh_coemission/              CarbonCloud / MyEmissions 爬蟲
  rose_ciemission/               環境部碳足跡 API
```
