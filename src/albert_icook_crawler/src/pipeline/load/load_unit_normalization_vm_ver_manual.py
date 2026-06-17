import pandas as pd

from datetime import datetime
from pathlib import Path

from albert_icook_crawler.src.utils.mysql_connection import *
from albert_icook_crawler.src.utils.get_logger import *

ROOT_DIR = Path(__file__).resolve().parents[3] # Root: albert_icook_crawler
FILENAME = os.path.basename(__file__).split(".")[0]

### Log ###
LOG_FILE_DIR = ROOT_DIR/ "src" / "logs" / f"logs={datetime.today().date()}"
LOG_FILE_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE_PATH = LOG_FILE_DIR /  f"{FILENAME}_{datetime.today().date()}.log"
LOGGER = get_logger(LOG_FILE_PATH, FILENAME)

### MySQL ###
# DB_NAME = "carbon_footprint"
TABLE_NAME = "unit_normalize"
MANUAL_DATE = "2025-11-27"
### CSV ###
CSV_FILE_PATH = ROOT_DIR / "data" / "db_ingredients" / f"icook_recipe_{MANUAL_DATE}_recipe_ingredients_unitN.csv"
MOVE_DIR = ROOT_DIR / "data" / "db_ingredients" / "ingredient_unit_normalization" / f"processed_ingredient_unit={MANUAL_DATE}"
MOVE_DIR.mkdir(exist_ok=True, parents=True)
MOVE_PATH = MOVE_DIR / f"icook_recipe_{MANUAL_DATE}_recipe_ingredients_unitN.csv"


def mysql_unit_normalization():
    """
    Goal:
    Upload the processed data of ingredient names into MySQL

    Algorithm:
    1- connect to MySQL V
    2- find csv
    3- check data type
    4- load data into the table (for loop)
    5- if succeeding, close
    6- rename file name to mark as processed
    """

    LOGGER.info(f"Start processing {FILENAME} ...")
    
    # Connect to MySQL
    LOGGER.info(f"Start connecting to MySQL ...")
    try:
        conn = vm_mysql_connection()
        LOGGER.info(f"Connected to MySQL")

         ### Insert data
        LOGGER.info(f"Start retrieving data from {CSV_FILE_PATH} ...")
        # Get CSV file
        try:
            with open(file=CSV_FILE_PATH, mode="r", encoding="utf-8-sig") as csv:
                recipe_df = pd.read_csv(csv)
                data_dict_list = recipe_df.to_dict(orient="records")
                LOGGER.info(f"Converted {len(data_dict_list)} rows into dictionary format.")
            
            LOGGER.info(f"Start processing uploading data.")
            try:
                cursor = conn.cursor()
                sql_template = f"""
                INSERT INTO `{TABLE_NAME}`
                    (`ori_ingredient_name`, `unit_name`, `weight_grams`, `ins_time`, `upd_time`, `u2g_status`)
                VALUES
                    (%(ingredients)s, %(unit_name)s, %(Normalized_Weight_g)s, DEFAULT, DEFAULT, 'done');
                """
                for item in data_dict_list:
                    try:        
                        cursor.execute(sql_template, item)
                        conn.commit()
                        LOGGER.info(f"Successfully inserted {item} records.")
                    except sql.MySQLError as e:
                        LOGGER.critical(f"Batch insert failed. Error: {e}")
                        continue

                cursor.close()
                LOGGER.info(f"Cursor has been closed.")
                conn.close()
                LOGGER.info(f"Disconnected the connection to MySQL server.")
                # os.rename(src=CSV_FILE_PATH, dst=MOVE_PATH)

            except sql.MySQLError as e:
                LOGGER.error(f"Cursor connection failed, {e}")

        except FileExistsError:
            LOGGER.error(f"File: {CSV_FILE_PATH} does't exist.")

    except sql.MySQLError:
        print(f"Connection failed,{e}")




if __name__ == "__main__":
    mysql_unit_normalization()
    