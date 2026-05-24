import os
import logging
import sys
import pymssql
import psycopg2
import config

def setup_logging():
    logger = logging.getLogger("migration_logger")
    logger.setLevel(logging.INFO)

    # Format log: Waktu - Level - Pesan
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Handler 1: Menulis ke file (migration.log)
    file_handler = logging.FileHandler("migration.log", encoding='utf-8')
    file_handler.setFormatter(formatter)

    # Handler 2: Menampilkan di layar terminal
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    # Tambahkan handler ke logger
    if not logger.handlers:
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    return logger

def clean_name(name):
    """
    Mengubah nama menjadi lowercase dan membungkusnya dengan kutip ganda.
    Jika ada skema (contoh: mgr.cf_sys_spec), akan diubah menjadi "mgr"."cf_sys_spec"
    Juga berfungsi untuk nama kolom biasa: 'NamaKolom' -> '"namakolom"'
    """
    if not name: 
        return ""
    
    # Deteksi jika ada pemisah titik (skema.tabel)
    if "." in name:
        parts = name.split(".")
        # Bersihkan masing-masing bagian lalu gabungkan kembali dengan titik
        return ".".join([f'"{p.lower().strip()}"' for p in parts])
    else:
        # Jika tidak ada titik (hanya nama biasa)
        return f'"{name.lower().strip()}"'

def format_columns(col_list):
    """Mengubah list nama kolom menjadi string yang dipisahkan koma"""
    return ", ".join([clean_name(col) for col in col_list])

def check_connections():
    """Verifies connectivity to both databases."""
    logger = logging.getLogger("migration_logger")
    
    logger.info("=== Initiating Database Connection Verification ===")
    status_ok = True
    ms_conn = None
    pg_conn = None

    ms_cfg = config.get_ms_config()
    ms_server = ms_cfg.get('server') or ms_cfg.get('host', 'Unknown')
    ms_db = ms_cfg.get('database', 'Unknown')
    try:
        ms_conn = pymssql.connect(**ms_cfg)
        logger.info(f"[OK] Successfully established connection to the Source MSSQL Database. (Server: {ms_server}, DB: {ms_db})")
    except Exception as e:
        logger.error(f"[FAILED] Unable to connect to the Source MSSQL Database [{ms_server} -> {ms_db}]: {e}")
        status_ok = False
    
    pg_cfg = config.get_pg_config()
    pg_host = pg_cfg.get('host', 'Unknown')
    pg_db = pg_cfg.get('database', 'Unknown')

    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        logger.info(f"[OK] Successfully established connection to the Target PostgreSQL Database. (Host: {pg_host}, DB: {pg_db})")
    except Exception as e:
        logger.error(f"[FAILED] Unable to connect to the Target PostgreSQL Database [{pg_host} -> {pg_db}]: {e}")
        status_ok = False

    if ms_conn: ms_conn.close()
    if pg_conn: pg_conn.close()

    logger.info("=== Connection Verification Concluded ===")
    return status_ok

def save_sql_to_file(subfolder, file_name, sql_content):
    base_dir = "exported_sql"
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    target_dir = os.path.join(base_dir, db_name, subfolder)
    
    if not os.path.exists(target_dir):
        os.makedirs(target_dir)
        
    file_path = os.path.join(target_dir, file_name)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(sql_content)