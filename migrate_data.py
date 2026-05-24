import os
import pymssql
import psycopg2
import time
import sys
from psycopg2.extras import execute_batch

import config
from utils import clean_name, format_columns, setup_logging, check_connections

logger = setup_logging()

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

        psycopg2.extras.register_uuid()
        
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()
        
        # Extract metadata for Source Table (MSSQL format: dbo.table_name)
        ms_cur.execute(f"SELECT TOP 0 * FROM {table_name}")
        raw_columns = [col[0] for col in ms_cur.description]
        
        # --- LOGIKA PEMETAAN SKEMA TARGET ---
        # Pisahkan nama skema dan nama tabel dari MSSQL
        schema_part, table_part = table_name.split('.')
        # Ubah 'dbo' menjadi 'public' untuk target di PostgreSQL
        target_schema = 'public' if schema_part.lower() == 'dbo' else schema_part
        # Gabungkan kembali untuk PostgreSQL
        target_table = clean_name(f"{target_schema}.{table_part}")
        
        # Construct PostgreSQL INSERT Statement
        col_list = format_columns(raw_columns)
        placeholders = ", ".join(["%s"] * len(raw_columns))

        insert_query = f"INSERT INTO {target_table} ({col_list}) VALUES ({placeholders})"
        
        current_datetime = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"\n[*] Processing [{current_idx}/{total_tables}]: {table_name} -> {target_table} [{current_datetime}]")
        
        ms_cur.execute(f"SELECT COUNT(*) FROM {table_name}")
        table_total_rows = ms_cur.fetchone()[0]

        ms_cur.execute(f"SELECT * FROM {table_name}")

        total_rows = 0
        while True:
            rows = ms_cur.fetchmany(batch_size)
            if not rows:
                break

            cleaned_rows = []
            for row in rows:
                cleaned_row = tuple(int(val) if isinstance(val, bool) else val for val in row)
                cleaned_rows.append(cleaned_row)

            psycopg2.extras.execute_batch(pg_cur, insert_query, cleaned_rows)
            pg_conn.commit()

            total_rows += len(rows)
            print(f"    > {total_rows}/{table_total_rows} rows successfully synchronized...", end='\r')

        duration = round(time.time() - start_time, 2)
        # logger.info(f"[SUCCESS] {table_name}: {total_rows} rows transferred in {duration} seconds.")
        
    except Exception as e:
        logger.error(f"[ERROR] Critical exception during migration of {table_name}: {str(e)}")
        if pg_conn:
            pg_conn.rollback()
    finally:
        if ms_conn: ms_conn.close()
        if pg_conn: pg_conn.close()

def execute_global_migration():
    """Orchestrates the entire migration sequence across all populated tables."""
    logger.info("=== Commencing Global Data Migration Sequence ===")
    
    # 1. Fetch all valid tables
    target_tables = get_populated_tables()
    total_tables = len(target_tables)
    
    if total_tables == 0:
        logger.warning("No populated tables were found in the source database. Aborting sequence.")
        return
    
    # 2. Iterate through each table
    for idx, table in enumerate(target_tables, start=1):
        migrate_single_table(table, idx, total_tables)

    logger.info("=== Global Data Migration Sequence Concluded Successfully ===")
    print("\n\n[COMPLETED] The global data migration sequence has been successfully concluded.")

def execute_sequence_sync():
    """Adjusts all PostgreSQL Identity sequences to match the current maximum ID value in each table."""
    logger.info("=== Commencing Sequence Synchronization ===")
    pg_conn = None
    
    try:
        pg_conn = psycopg2.connect(**config.get_pg_config())
        pg_cur = pg_conn.cursor()
        
        # Skrip PL/pgSQL otomatis untuk mencari kolom IDENTITY dan melakukan setval()
        sync_query = """
        DO $$
        DECLARE
            r RECORD;
        BEGIN
            FOR r IN (
                SELECT table_schema, table_name, column_name 
                FROM information_schema.columns 
                WHERE is_identity = 'YES'
            ) 
            LOOP
                EXECUTE format(
                    'SELECT setval(pg_get_serial_sequence(%L, %L), COALESCE(max(%I), 1)) FROM %I.%I',
                    r.table_schema || '.' || r.table_name, r.column_name, r.column_name, r.table_schema, r.table_name
                );
            END LOOP;
        END $$;
        """
        
        print("\n[*] Synchronizing auto-increment sequences across all tables...")
        pg_cur.execute(sync_query)
        pg_conn.commit()
        
        logger.info("[SUCCESS] All sequences have been successfully synchronized with existing data.")
        print("[OK] Sequence synchronization concluded successfully.")
        
    except Exception as e:
        logger.error(f"[ERROR] Failed to synchronize sequences: {str(e)}")
        if pg_conn:
            pg_conn.rollback()
    finally:
        if pg_conn:
            pg_conn.close()

if __name__ == "__main__":
    # 1. Verify Connectivity
    if check_connections():
        # 2. Execute full autonomous migration
        execute_global_migration()
        # 3. Synchronize sequences immediately after migration
        execute_sequence_sync()
    else:
        logger.error("Migration sequence aborted due to connectivity issues.")
        sys.exit(1)