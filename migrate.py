import os
import pymssql
import psycopg2
import time
import sys
from psycopg2.extras import execute_batch

import config
from utils import clean_name, format_columns, setup_logging

# Inisialisasi Logger
logger = setup_logging()

def check_connections():
    """Verifies connectivity to both databases prior to executing migration."""
    logger.info("=== Initiating Database Connection Verification ===")
    status_ok = True
    ms_conn = None
    pg_conn = None

    # 1. Cek Koneksi MSSQL (Sumber)
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        logger.info("[OK] Successfully established connection to the Source MSSQL Database.")
    except Exception as e:
        logger.error(f"[FAILED] Unable to connect to the Source MSSQL Database: {e}")
        status_ok = False

    # 2. Cek Koneksi PostgreSQL (Tujuan)
    try:
        pg_conn = psycopg2.connect(**config.get_pg_config())
        logger.info("[OK] Successfully established connection to the Target PostgreSQL Database.")
    except Exception as e:
        logger.error(f"[FAILED] Unable to connect to the Target PostgreSQL Database: {e}")
        status_ok = False

    # Tutup koneksi pengetesan
    if ms_conn: ms_conn.close()
    if pg_conn: pg_conn.close()

    logger.info("=== Connection Verification Concluded ===")
    return status_ok

def get_populated_tables():
    """
    Retrieves a list of tables (formatted as schema.table) from MSSQL 
    that contain at least one row, completely bypassing empty tables.
    """
    ms_conn = None
    tables = []
    
    logger.info("Scanning source database for schemas and populated tables...")
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()
        
        # Highly optimized query using MSSQL internal system tables
        query = """
        SELECT 
            s.name AS schema_name,
            t.name AS table_name
        FROM sys.tables t
        INNER JOIN sys.schemas s ON t.schema_id = s.schema_id
        INNER JOIN sys.partitions p ON t.object_id = p.object_id
        WHERE p.index_id IN (0, 1) AND p.rows > 0
        GROUP BY s.name, t.name
        ORDER BY s.name, t.name;
        """
        
        ms_cur.execute(query)
        rows = ms_cur.fetchall()
        
        for row in rows:
            schema_name = row[0]
            table_name = row[1]
            tables.append(f"{schema_name}.{table_name}")
            
        logger.info(f"Scan complete. Discovered {len(tables)} tables containing data.")
        return tables
        
    except Exception as e:
        logger.error(f"[ERROR] Failed to retrieve table metadata: {e}")
        return []
    finally:
        if ms_conn: ms_conn.close()

def migrate_single_table(table_name, current_idx, total_tables):
    """Core logic for migrating data from a specific MSSQL table to PostgreSQL."""
    start_time = time.time()
    batch_size = int(os.getenv("BATCH_SIZE", 1000))
    
    ms_conn = None
    pg_conn = None
    
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        pg_conn = psycopg2.connect(**config.get_pg_config())
        
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()
        
        logger.info(f"[{current_idx}/{total_tables}] Preparing migration for table: {table_name}")

        # Extract metadata
        ms_cur.execute(f"SELECT TOP 0 * FROM {table_name}")
        raw_columns = [col[0] for col in ms_cur.description]
        
        # Construct PostgreSQL INSERT Statement
        col_list = format_columns(raw_columns)
        placeholders = ", ".join(["%s"] * len(raw_columns))
        target_table = clean_name(table_name)
        
        insert_query = f"INSERT INTO {target_table} ({col_list}) VALUES ({placeholders})"
        
        print(f"\n[*] Processing [{current_idx}/{total_tables}]: {table_name} -> {target_table}")
        
        # Execute data extraction
        ms_cur.execute(f"SELECT * FROM {table_name}")
        
        total_rows = 0
        while True:
            rows = ms_cur.fetchmany(batch_size)
            if not rows:
                break
            
            # Execute batch insert
            execute_batch(pg_cur, insert_query, rows)
            pg_conn.commit()
            
            total_rows += len(rows)
            print(f"    > {total_rows} rows successfully synchronized...", end='\r')
            
        duration = round(time.time() - start_time, 2)
        logger.info(f"[SUCCESS] {table_name}: {total_rows} rows transferred in {duration} seconds.")
        
    except Exception as e:
        logger.error(f"[ERROR] Critical exception during migration of {table_name}: {str(e)}")
        if pg_conn:
            pg_conn.rollback()
    finally:
        if ms_conn: ms_conn.close()
        if pg_conn: pg_conn.close()

def execute_global_migration():
    """Orchestrates the entire migration sequence across all populated tables."""
    logger.info("=== Commencing Global Migration Sequence ===")
    
    # 1. Fetch all valid tables
    target_tables = get_populated_tables()
    total_tables = len(target_tables)
    
    if total_tables == 0:
        logger.warning("No populated tables were found in the source database. Aborting sequence.")
        return

    # 2. Iterate through each table
    for idx, table in enumerate(target_tables, start=1):
        migrate_single_table(table, idx, total_tables)
        
    logger.info("=== Global Migration Sequence Concluded Successfully ===")
    print("\n\n[COMPLETED] The global migration sequence has been successfully concluded. Please review migration.log for detailed audit trails.")

if __name__ == "__main__":
    # 1. Verify Connectivity
    if check_connections():
        # 2. Execute full autonomous migration
        execute_global_migration()
    else:
        logger.error("Migration sequence aborted due to connectivity issues. Please review your .env configuration.")
        sys.exit(1)