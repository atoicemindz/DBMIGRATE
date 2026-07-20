import os
import pymssql
import psycopg2
import logging
import re
from collections import defaultdict
import config
from utils import save_sql_to_file, clean_name

logger = logging.getLogger("migration_logger")

def extract_triggers():
    """Extracts triggers from MSSQL, auto-converts, and saves to 'triggers/extract'."""
    ms_conn = None
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()

        trigger_query = """
        SELECT 
            s.name AS schema_name,
            t.name AS table_name,
            tr.name AS trigger_name,
            m.definition AS trigger_definition
        FROM sys.triggers tr
        JOIN sys.tables t ON tr.parent_id = t.object_id
        JOIN sys.schemas s ON t.schema_id = s.schema_id
        JOIN sys.sql_modules m ON tr.object_id = m.object_id
        WHERE t.is_ms_shipped = 0
        ORDER BY s.name, t.name, tr.name;
        """
        
        logger.info("Extracting Trigger metadata from source database...")
        ms_cur.execute(trigger_query)
        rows = ms_cur.fetchall()
        
        total_triggers = len(rows)
        if total_triggers == 0:
            print("\n[OK] No triggers found. Concluding Phase 6 Extraction.")
            return

        print(f"\n[*] Processing {total_triggers} triggers using original MSSQL names...")
        
        for row in rows:
            schema_name, table_name, trg_name_ms, definition = row
            
            # --- 1. VARIABEL UNTUK ISI KETERANGAN SQL ---
            target_schema = 'public' if schema_name.lower() == 'dbo' else clean_name(schema_name)
            clean_tbl = clean_name(table_name)
            target_trg_name = clean_name(trg_name_ms)
            func_name = f"{target_trg_name}_func"
            
            # --- 2. VARIABEL AMAN UNTUK NAMA FILE WINDOWS ---
            file_schema = target_schema.replace('"', '')
            file_tbl = clean_tbl.replace('"', '')
            file_trg = target_trg_name.replace('"', '')
            
            # Siapkan kueri asli MSSQL untuk ditempel sebagai referensi
            formatted_ms_def = definition.replace('\r\n', '\n').strip()

            # Auto-Convert Logic (Cari aksi INSERT/UPDATE/DELETE)
            action_match = re.search(r'(?:FOR|AFTER)\s+([A-Z\s,]+)', formatted_ms_def, re.IGNORECASE)
            raw_actions = action_match.group(1).upper() if action_match else "UNKNOWN"

            # PL/pgSQL Heuristics
            pg_logic = formatted_ms_def
            pg_logic = re.sub(r'CREATE\s+TRIGGER.*?AS\s+BEGIN', 'BEGIN', pg_logic, flags=re.IGNORECASE | re.DOTALL)
            pg_logic = re.sub(r'\binserted\b', 'NEW', pg_logic, flags=re.IGNORECASE)
            pg_logic = re.sub(r'\bdeleted\b', 'OLD', pg_logic, flags=re.IGNORECASE)
            pg_logic = re.sub(r'SET\s+NOCOUNT\s+ON;?', '-- SET NOCOUNT ON (Removed)', pg_logic, flags=re.IGNORECASE)
            
            return_var = "OLD" if "DELETE" in raw_actions and "INSERT" not in raw_actions else "NEW"
            pg_logic = re.sub(r'END\s*$', f'    RETURN {return_var};\nEND;', pg_logic, flags=re.IGNORECASE)

            # --- SCRIPT FINAL: Menyatukan Referensi MSSQL & Hasil Konversi ---
            pg_full_script = f"""-- ==========================================
-- AUTO-CONVERTED POSTGRESQL TRIGGER
-- Source: {trg_name_ms} | Table: {clean_tbl}
-- NOTE: Please review this logic before moving to the 'deploy' folder.
-- ==========================================
/* 
--- ORIGINAL MSSQL SCRIPT FOR REFERENCE ---
{formatted_ms_def}
-------------------------------------------
*/

-- STEP 1: CREATE FUNCTION
CREATE OR REPLACE FUNCTION {target_schema}.{func_name}()
RETURNS TRIGGER AS $$
{pg_logic}
$$ LANGUAGE plpgsql;

-- STEP 2: ATTACH TRIGGER
DROP TRIGGER IF EXISTS {target_trg_name} ON {target_schema}.{clean_tbl};
CREATE TRIGGER {target_trg_name}
AFTER {raw_actions.strip()} ON {target_schema}.{clean_tbl}
FOR EACH ROW
EXECUTE FUNCTION {target_schema}.{func_name}();
"""
            # Gunakan variabel aman untuk menyimpan file Postgres
            pg_filename = f"{file_schema}.{file_tbl}_{file_trg}.sql".lower()
            
            # ---> SAVE ONLY TO EXTRACT FOLDER
            save_sql_to_file("triggers/extract", pg_filename, pg_full_script)
            print(f"    > [EXTRACTED] Trigger {file_trg} saved to extract folder".ljust(80), end='\r')

        print(f"\n\n[OK] Extraction Completed. Generated {total_triggers} files in 'triggers/extract/'.")
        print("     Please review them, and move the ready ones to 'triggers/deploy/' for execution.")
        logger.info(f"Phase 6: Extracted {total_triggers} triggers using original names.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Trigger extraction aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()

def deploy_triggers():
    """Executes reviewed .sql files located in the 'triggers/deploy' folder."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    # Target now points strictly to the deploy folder
    target_dir = os.path.join("exported_sql", db_name, "triggers", "deploy")

    if not os.path.exists(target_dir):
        print(f"\n [!] Directory not found: {target_dir}")
        print("     Please move your reviewed .sql files into the 'deploy' folder first.")
        # Attempt to auto-create the folder to help the user
        os.makedirs(target_dir, exist_ok=True)
        return

    sql_files = [f for f in os.listdir(target_dir) if f.endswith('.sql')]
    sql_files.sort()

    if not sql_files:
        print(f"\n [!] No .sql files found in {target_dir}.")
        print("     Move your reviewed scripts here from the 'extract' folder.")
        return

    print(f"\n[*] Discovered {len(sql_files)} trigger scripts. Initiating deployment...")
    
    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        success_count = 0

        for file_name in sql_files:
            file_path = os.path.join(target_dir, file_name)
            with open(file_path, 'r', encoding='utf-8') as f:
                sql_content = f.read()

            # Skip explicitly failed files
            if "-- [FAILED" in sql_content:
                print(f"    > [SKIPPED] {file_name} (Requires manual fix)".ljust(80), end='\r')
                continue

            try:
                pg_cur.execute(sql_content)
                pg_conn.commit()
                success_count += 1
                
                # No file rewrite on success! Highly efficient.
                print(f"    > [DEPLOYED] Executed: {file_name}".ljust(80), end='\r')
                
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                
                # Only rewrite the file if there's an error
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [FAILED MANUAL REVIEW NEEDED]\n-- Reason: {error_msg}\n\n{sql_content}")
                    
                print(f"    > [FAILED] Check: {file_name}".ljust(80), end='\r')
                logger.error(f"[ERROR] Failed to deploy trigger in {file_name}. Reason: {error_msg}")

        print(f"\n[OK] Deployment Concluded. Successfully deployed {success_count}/{len(sql_files)} triggers.")
        logger.info(f"Phase 6: Deployed {success_count} triggers.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Trigger deployment aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def drop_all_triggers():
    """Drops ALL non-system triggers AND their associated functions in PostgreSQL."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    print("\n" + "!"*80)
    print(" [!!!] WARNING: DESTRUCTIVE ACTION [!!!]")
    print(f" This will DROP ALL Triggers AND Trigger Functions in DB: {db_name}")
    print("!"*80)
    
    confirmation = input(f" Type '{db_name}' to confirm: ").strip()
    
    if confirmation != db_name:
        print("\n [X] Confirmation failed. Aborting drop operation.")
        return

    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        
        # In PostgreSQL, dropping a trigger doesn't drop the function. We must drop both.
        drop_query = """
        SELECT 
            n.nspname AS schema_name,
            c.relname AS table_name,
            t.tgname AS trigger_name,
            p.proname AS function_name
        FROM pg_trigger t
        JOIN pg_class c ON t.tgrelid = c.oid
        JOIN pg_namespace n ON c.relnamespace = n.oid
        JOIN pg_proc p ON t.tgfoid = p.oid
        WHERE t.tgisinternal = false
        AND n.nspname NOT LIKE 'pg_%'
        AND n.nspname != 'information_schema';
        """
        
        pg_cur.execute(drop_query)
        triggers = pg_cur.fetchall()
        
        if not triggers:
            print("\n [*] No custom triggers found to drop.")
            return
            
        print(f"\n[*] Found {len(triggers)} triggers. Dropping triggers and functions...")
        success_count = 0
        
        for schema_name, table_name, trigger_name, function_name in triggers:
            clean_schema = clean_name(schema_name)
            
            # 1. Drop the Trigger
            sql_trg = f"DROP TRIGGER IF EXISTS {clean_name(trigger_name)} ON {clean_schema}.{clean_name(table_name)};"
            # 2. Drop the Function
            sql_func = f"DROP FUNCTION IF EXISTS {clean_schema}.{clean_name(function_name)}();"
            
            try:
                pg_cur.execute(sql_trg)
                pg_cur.execute(sql_func)
                success_count += 1
                print(f"    > [DROPPED] Trigger & Func: {trigger_name}".ljust(80), end='\r')
            except Exception as e:
                print(f"\n    > [ERROR] Failed to drop {trigger_name}: {e}")
                
        pg_conn.commit()
        print(f"\n\n [OK] Successfully dropped {success_count} triggers and their functions.")
        logger.info(f"Phase 6: Dropped {success_count} triggers and functions from {db_name}.")
        
    except Exception as e:
        if pg_conn: pg_conn.rollback()
        logger.error(f"[ERROR] Trigger drop operation aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def execute_triggers_migration():
    """Handles Phase 6: Trigger Migration in separated menu options."""
    logger.info("=== Phase 6: Commencing Trigger Migration Pipeline ===")
    
    print("\n" + "="*80)
    print(" [?] Select Trigger Migration Mode:")
    print("     [1] Extract & Auto-Convert from MSSQL (Saves to 'triggers/extract')")
    print("     [2] Deploy Reviewed Triggers (Executes from 'triggers/deploy')")
    print("     [3] [DANGER] Drop ALL Triggers & Trigger Functions in PostgreSQL")
    print("     [0] Return to Main Menu")
    print("="*80)
    
    choice = ""
    while choice not in ['0', '1', '2', '3']:
        choice = input(" Select option [0-3]: ").strip()

    if choice == '1':
        extract_triggers()
    elif choice == '2':
        deploy_triggers()
    elif choice == '3':
        drop_all_triggers()
    elif choice == '0':
        print("\n [*] Returning to Main Menu...")
        return
