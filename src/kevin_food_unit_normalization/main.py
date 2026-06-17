import pandas as pd
import json
import time
import os
import re
import argparse
from collections import Counter
from pathlib import Path
from typing import List, Dict, Optional, Union
from google import genai
from google.genai import types
from kafka import KafkaProducer

# Pure conversion logic lives in normalizer_rules.py so it can be unit-tested
# without pandas/genai/kafka. See test_normalizer_rules.py.
from normalizer_rules import (
    STANDARD_RULES,
    SPECIFIC_RULES,
    VOLUME_TO_ML,
    match_specific_rule,
    parse_weight,
    resolve,
)
# Pydantic schema validation for LLM responses (reject malformed output at the
# boundary instead of corrupting the cache). See schemas.py.
from schemas import parse_llm_response, LLMResponseError

# ================= CONFIGURATION =================
# 請記得確認這裡的 API KEY
API_KEY = os.getenv("GEMINI_API_KEY", "請填入API KEY")
MODEL_NAME = "gemini-2.5-flash"
KAFKA_SERVER = 'kafka:9092'  # Docker 內部使用的 Kafka 位址

# 檔案路徑
CURRENT_DIR = Path(__file__).parent
MAPPING_DB_FILE = CURRENT_DIR / "unit_mapping_db.csv"


class IngredientNormalizer:
    def __init__(self, kafka_server=KAFKA_SERVER):
        self.client = genai.Client(api_key=API_KEY)
        self.mapping_db = self._load_mapping_db()
        self.kafka_producer = self._init_kafka_producer(kafka_server)
        
    def _init_kafka_producer(self, server):
        """初始化 Kafka (新增功能)"""
        try:
            producer = KafkaProducer(
                bootstrap_servers=[server],
                value_serializer=lambda x: json.dumps(x, ensure_ascii=False).encode('utf-8')
            )
            print(f" Kafka 連線成功：{server}")
            return producer
        except Exception as e:
            print(f" Kafka 連線失敗 ({server}) - 將只執行運算不傳送: {e}")
            return None

    def _load_mapping_db(self) -> pd.DataFrame:
        """(完全保留你的原始邏輯)"""
        if MAPPING_DB_FILE.exists():
            try:
                return pd.read_csv(MAPPING_DB_FILE)
            except pd.errors.EmptyDataError:
                pass
        print(" 建立新的 AI 知識庫")
        return pd.DataFrame(columns=['Ingredient_Name', 'Unit', 'Grams_Per_Unit'])

    def _save_mapping_db(self):
        """(完全保留你的原始邏輯)"""
        if not self.mapping_db.empty:
            self.mapping_db.to_csv(MAPPING_DB_FILE, index=False, encoding='utf-8-sig')

    def _clean_and_parse_json(self, text: str) -> Optional[Dict]:
        """(完全保留你的原始邏輯)"""
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pattern = r'```json\s*(.*?)\s*```'
            match = re.search(pattern, text, re.DOTALL)
            if match:
                try: return json.loads(match.group(1))
                except: pass
            clean_text = text.replace('```json', '').replace('```', '').strip()
            try: return json.loads(clean_text)
            except: return None

    def ask_gemini(self, items_chunk: List[Dict]) -> Optional[Dict]:
        """(完全保留你的原始邏輯)"""
        json_str = json.dumps(items_chunk, ensure_ascii=True)
        prompt = f"""
        You are a helper for normalizing recipe ingredient units to grams (g).
        Input Data (JSON): {json_str}
        Please output a JSON object with format: {{ "items": [ {{ "name": "...", "unit": "...", "g_per_unit": float }} ] }}
        Rules:
        1. Estimate weight in grams for 1 unit.
        2. For vague units, use approx values (0.5-2.0).
        3. If unknown, return 0.
        """
        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = self.client.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt,
                    config=types.GenerateContentConfig(response_mime_type="application/json")
                )
                # Validate against the schema; a malformed/hallucinated response
                # is rejected here instead of silently poisoning the cache.
                batch = parse_llm_response(response.text)
                return batch.model_dump()
            except LLMResponseError as e:
                print(f" Invalid LLM response ({attempt+1}/{max_retries}): {e}")
                time.sleep(2)
            except Exception as e:
                print(f" API Error ({attempt+1}/{max_retries}): {e}")
                time.sleep(2)
        return None

    def process_pipeline(self, input_csv_path: Path, kafka_topic: str, source_name: str):
        """
        主流程：讀取 CSV -> AI 補全 -> 計算重量 -> 寫入 Kafka
        """
        print(f"\n 開始處理 Pipeline")
        print(f" 來源檔案: {input_csv_path}")
        
        try:
            df = pd.read_csv(input_csv_path)
        except FileNotFoundError:
            print(f" 找不到檔案：{input_csv_path}")
            return

        if 'Unit' not in df.columns or 'Ingredient_Name' not in df.columns:
            print(" CSV 欄位錯誤")
            return

        # === 第一階段：AI 補全 (完全保留你的原始邏輯) ===
        candidates = df[df['Unit'].notna()][['Ingredient_Name', 'Unit']].drop_duplicates()
        existing_db_keys = set(zip(self.mapping_db['Ingredient_Name'], self.mapping_db['Unit']))
        
        unknown_pairs = []
        for _, row in candidates.iterrows():
            name, unit = str(row['Ingredient_Name']), str(row['Unit'])
            if unit in STANDARD_RULES or unit in VOLUME_TO_ML: continue

            if match_specific_rule(name, unit) is not None: continue

            if (name, unit) in existing_db_keys: continue
            unknown_pairs.append({'name': name, 'unit': unit})
        
        print(f" 需透過 AI 估算的特殊組合：{len(unknown_pairs)} 筆")

        if unknown_pairs:
            BATCH_SIZE = 30
            print(f"🤖 開始呼叫 Gemini API (共 {len(unknown_pairs)} 筆)...")
            for i in range(0, len(unknown_pairs), BATCH_SIZE):
                batch = unknown_pairs[i:i+BATCH_SIZE]
                result = self.ask_gemini(batch)
                
                batch_new_records = []
                if result and 'items' in result:
                    for item in result['items']:
                        batch_new_records.append({
                            'Ingredient_Name': item.get('name', 'Unknown'),
                            'Unit': item.get('unit', 'Unknown'),
                            'Grams_Per_Unit': item.get('g_per_unit', 0)
                        })
                
                if batch_new_records:
                    new_df = pd.DataFrame(batch_new_records)
                    self.mapping_db = pd.concat([self.mapping_db, new_df], ignore_index=True) if not self.mapping_db.empty else new_df
                    self._save_mapping_db()
                
                time.sleep(2) 

        # === 第二階段：計算與傳輸 (改為迴圈以支援 Kafka) ===
        print(" 正在進行單位換算並寫入 Kafka...")
        
        if not self.mapping_db.empty:
            ai_mapping = dict(zip(zip(self.mapping_db['Ingredient_Name'], self.mapping_db['Unit']), self.mapping_db['Grams_Per_Unit']))
        else:
            ai_mapping = {}

        count = 0
        method_stats: Counter = Counter()
        for _, row in df.iterrows():
            # --- [核心邏輯：委派給 normalizer_rules 的純函式] ---
            u = str(row.get('Unit', ''))
            name = str(row.get('Ingredient_Name', ''))

            w = parse_weight(row.get('Weight'), u)
            normalized_g, method = resolve(name, u, w, ai_mapping)
            method_stats[method] += 1

            # 準備寫入資料
            data_row = row.to_dict()
            data_row['Normalized_Weight_g'] = normalized_g
            data_row['data_source'] = source_name # 新增：來源標記

            # 寫入 Kafka
            if self.kafka_producer:
                self.kafka_producer.send(kafka_topic, value=data_row)
                count += 1
                if count % 50 == 0:
                    print(f" 已傳送 {count} 筆...")

        if self.kafka_producer:
            self.kafka_producer.flush()
            self.kafka_producer.close()

        # Cache observability: how each row was resolved, and how many LLM calls
        # the cache saved at serve time.
        print(f" 單位換算來源分布: {dict(method_stats)}")
        print(f" cache 命中（serve 時省下的 AI 呼叫）: {method_stats['ai_cache']} 筆")
        print(f" 全部完成！共寫入 {count} 筆資料到 Topic: {kafka_topic}")

if __name__ == "__main__":
    # 接收 Airflow 傳來的參數
    parser = argparse.ArgumentParser(description='通用食材正規化工具')
    parser.add_argument('--input', required=True, help='輸入的 CSV 檔案路徑')
    parser.add_argument('--topic', required=True, help='要寫入的 Kafka Topic')
    parser.add_argument('--source', required=True, help='資料來源標記 (如: ytower, icook)')
    
    args = parser.parse_args()
    
    input_path = Path(args.input)
    if input_path.exists():
        normalizer = IngredientNormalizer()
        normalizer.process_pipeline(input_path, args.topic, args.source)
    else:
        print(f" 錯誤：找不到輸入檔案 {input_path}")