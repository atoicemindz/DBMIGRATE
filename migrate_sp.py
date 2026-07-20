import os
import pymssql
import psycopg2
import logging
import re
from collections import defaultdict
import config
from utils import save_sql_to_file, clean_name

logger = logging.getLogger("migration_logger")

def extract_sps():
    """Extracts SPs from MSSQL exactly as they are (no auto-conversion) and saves to 'sp/extract'."""
    ms_conn = None
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()

        # Query to get all user-defined Stored Procedures
        sp_query = """
        SELECT 
            s.name AS schema_name,
            p.name AS sp_name,
            m.definition AS sp_definition
        FROM sys.procedures p
        JOIN sys.schemas s ON p.schema_id = s.schema_id
        JOIN sys.sql_modules m ON p.object_id = m.object_id
        WHERE p.is_ms_shipped = 0
        ORDER BY s.name, p.name;
        """
        
        logger.info("Extracting raw Stored Procedure metadata from source database...")
        ms_cur.execute(sp_query)
        rows = ms_cur.fetchall()
        
        total_sps = len(rows)
        if total_sps == 0:
            print("\n[OK] No Stored Procedures found. Concluding Phase 7 Extraction.")
            return

        print(f"\n[*] Processing {total_sps} Stored Procedures (Raw Extraction)...")
        
        for row in rows:
            schema_name, sp_name_ms, definition = row
            
            # --- GUARD CLAUSE: Mencegah crash jika SP terenkripsi atau user kurang hak akses ---
            if definition is None:
                definition = "/* MISSING DEFINITION: The stored procedure is either encrypted or the user lacks VIEW DEFINITION permissions. */\n"
                logger.warning(f"[SKIP] SP {sp_name_ms} definition is NULL.")
            
            # --- 1. Variables for Information ---
            target_schema = 'public' if schema_name.lower() == 'dbo' else clean_name(schema_name)
            target_sp_name = clean_name(sp_name_ms)
            
            # --- 2. Safe Variables for Windows File Naming ---
            file_schema = target_schema.replace('"', '')
            file_sp = target_sp_name.replace('"', '')
            
            # Ambil kueri asli persis seperti di MSSQL
            formatted_ms_def = definition.replace('\r\n', '\n').strip()

            # Bentuk file hanya dengan Header + Kueri Asli
            pg_full_script = f"""-- ==========================================
-- RAW MSSQL STORED PROCEDURE
-- Source: {sp_name_ms} | Schema: {target_schema}
-- NOTE: This is the exact T-SQL script extracted from MSSQL.
--       You must completely rewrite this into PL/pgSQL before deploying.
-- ==========================================

{formatted_ms_def}
"""
            pg_filename = f"{file_schema}.{file_sp}.sql".lower()
            
            # ---> SAVE ONLY TO EXTRACT FOLDER
            save_sql_to_file("sp/extract", pg_filename, pg_full_script)
            print(f"    > [EXTRACTED] SP {file_sp} saved to extract folder".ljust(80), end='\r')

        print(f"\n\n[OK] Extraction Completed. Generated {total_sps} raw files in 'sp/extract/'.")
        print("     Please rewrite them into PostgreSQL format, then move to 'sp/deploy/' for execution.")
        logger.info(f"Phase 7: Extracted {total_sps} raw Stored Procedures.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] SP extraction aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()
def deploy_sps():
    """Executes reviewed .sql files located in the 'sp/deploy' folder."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    target_dir = os.path.join("exported_sql", db_name, "sp", "deploy")

    if not os.path.exists(target_dir):
        print(f"\n [!] Directory not found: {target_dir}")
        print("     Please move your reviewed .sql files into the 'sp/deploy' folder first.")
        os.makedirs(target_dir, exist_ok=True)
        return

    sql_files = [f for f in os.listdir(target_dir) if f.endswith('.sql')]
    sql_files.sort()

    if not sql_files:
        print(f"\n [!] No .sql files found in {target_dir}.")
        print("     Move your reviewed scripts here from the 'sp/extract' folder.")
        return

    print(f"\n[*] Discovered {len(sql_files)} SP scripts. Initiating deployment...")
    
    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        success_count = 0

        for file_name in sql_files:
            file_path = os.path.join(target_dir, file_name)
            with open(file_path, 'r', encoding='utf-8') as f:
                sql_content = f.read()

            if "-- [FAILED" in sql_content:
                print(f"    > [SKIPPED] {file_name} (Requires manual fix)".ljust(80), end='\r')
                continue

            try:
                pg_cur.execute(sql_content)
                pg_conn.commit()
                success_count += 1
                print(f"    > [DEPLOYED] Executed: {file_name}".ljust(80), end='\r')
                
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [FAILED MANUAL REVIEW NEEDED]\n-- Reason: {error_msg}\n\n{sql_content}")
                    
                print(f"    > [FAILED] Check: {file_name}".ljust(80), end='\r')
                logger.error(f"[ERROR] Failed to deploy SP in {file_name}. Reason: {error_msg}")

        print(f"\n[OK] Deployment Concluded. Successfully deployed {success_count}/{len(sql_files)} SPs.")
        logger.info(f"Phase 7: Deployed {success_count} Stored Procedures.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] SP deployment aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def drop_all_sps():
    """Drops ALL non-system Stored Procedures in PostgreSQL."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    print("\n" + "!"*80)
    print(" [!!!] WARNING: DESTRUCTIVE ACTION [!!!]")
    print(f" This will DROP ALL Stored Procedures in DB: {db_name}")
    print(" (Standard Functions will remain intact)")
    print("!"*80)
    
    confirmation = input(f" Type '{db_name}' to confirm: ").strip()
    
    if confirmation != db_name:
        print("\n [X] Confirmation failed. Aborting drop operation.")
        return

    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        
        # PostgreSQL 11+ uses 'p' for procedures. We also fetch arguments because SPs can be overloaded.
        drop_query = """
        SELECT 
            n.nspname AS schema_name, 
            p.proname AS sp_name, 
            pg_get_function_identity_arguments(p.oid) AS sp_args
        FROM pg_proc p
        JOIN pg_namespace n ON p.pronamespace = n.oid
        WHERE p.prokind = 'p'
          AND n.nspname NOT LIKE 'pg_%'
          AND n.nspname != 'information_schema';
        """
        
        pg_cur.execute(drop_query)
        sps = pg_cur.fetchall()
        
        if not sps:
            print("\n [*] No custom Stored Procedures found to drop.")
            return
            
        print(f"\n[*] Found {len(sps)} Stored Procedures. Dropping...")
        success_count = 0
        
        for schema_name, sp_name, sp_args in sps:
            clean_schema = clean_name(schema_name)
            clean_sp = clean_name(sp_name)
            
            # Using full signature to avoid errors with overloaded procedures
            sql_drop = f"DROP PROCEDURE IF EXISTS {clean_schema}.{clean_sp}({sp_args});"
            
            try:
                pg_cur.execute(sql_drop)
                success_count += 1
                print(f"    > [DROPPED] SP: {clean_sp}".ljust(80), end='\r')
            except Exception as e:
                print(f"\n    > [ERROR] Failed to drop {clean_sp}: {e}")
                
        pg_conn.commit()
        print(f"\n\n [OK] Successfully dropped {success_count} Stored Procedures.")
        logger.info(f"Phase 7: Dropped {success_count} Stored Procedures from {db_name}.")
        
    except Exception as e:
        if pg_conn: pg_conn.rollback()
        logger.error(f"[ERROR] SP drop operation aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def execute_sp_migration():
    """Handles Phase 7: Stored Procedure Migration in separated menu options."""
    logger.info("=== Phase 7: Commencing Stored Procedure Migration Pipeline ===")
    
    print("\n" + "="*80)
    print(" [?] Select Stored Procedure Migration Mode:")
    print("     [1] Extract & Auto-Convert from MSSQL (Saves to 'sp/extract')")
    print("     [2] Deploy Reviewed Procedures (Executes from 'sp/deploy')")
    print("     [3] [DANGER] Drop ALL Stored Procedures in PostgreSQL")
    print("     [0] Return to Main Menu")
    print("="*80)
    
    choice = ""
    while choice not in ['0', '1', '2', '3']:
        choice = input(" Select option [0-3]: ").strip()

    if choice == '1':
        extract_sps()
    elif choice == '2':
        deploy_sps()
    elif choice == '3':
        drop_all_sps()
    elif choice == '0':
        print("\n [*] Returning to Main Menu...")
        return
