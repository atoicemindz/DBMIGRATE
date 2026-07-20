import os
import pymssql
import psycopg2
from collections import defaultdict

import config
from utils import clean_name, setup_logging, save_sql_to_file

logger = setup_logging()

def extract_indexes():
    """Extracts Index metadata from MSSQL and generates .sql files."""
    print("\n" + "="*60)
    print(" [?] Index Naming Convention Preference:")
    print("     [1] Retain original MSSQL index names")
    print("     [2] Standardize automatically (e.g., unci_tablename_1, nci_tablename_1)")
    print("="*60)
    
    naming_choice = ""
    while naming_choice not in ['1', '2']:
        naming_choice = input(" Select option [1-2]: ").strip()
    
    use_standard_names = (naming_choice == '2')
    if use_standard_names:
        logger.info("User opted for standardized index naming convention (nci/unci).")
    else:
        logger.info("User opted to retain original MSSQL index names.")

    ms_conn = None
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()

        idx_query = """
        SELECT 
            s.name AS schema_name,
            t.name AS table_name,
            i.name AS index_name,
            i.is_unique,
            c.name AS column_name,
            ic.is_descending_key,
            ic.is_included_column
        FROM sys.indexes i
        JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c ON ic.object_id = c.object_id AND c.column_id = ic.column_id
        JOIN sys.tables t ON i.object_id = t.object_id
        JOIN sys.schemas s ON t.schema_id = s.schema_id
        WHERE t.is_ms_shipped = 0 
        AND i.is_primary_key = 0 
        AND i.is_unique_constraint = 0
        AND i.type > 0
        ORDER BY s.name, t.name, i.name, ic.is_included_column, ic.key_ordinal;
        """
        
        logger.info("Extracting Index metadata from source database...")
        ms_cur.execute(idx_query)
        rows = ms_cur.fetchall()
        
        idx_dict = defaultdict(lambda: {'schema': '', 'table': '', 'index_name': '', 'is_unique': False, 'key_cols': [], 'include_cols': []})
        
        for row in rows:
            schema_name, table_name, index_name, is_unique, col_name, is_desc, is_included = row
            target_schema = 'public' if schema_name.lower() == 'dbo' else schema_name
            col_formatted = clean_name(col_name)
            
            idx_key = (target_schema, table_name, index_name)
            idx_dict[idx_key]['schema'] = target_schema
            idx_dict[idx_key]['table'] = table_name
            idx_dict[idx_key]['index_name'] = index_name
            idx_dict[idx_key]['is_unique'] = is_unique
            
            if is_included:
                idx_dict[idx_key]['include_cols'].append(col_formatted)
            else:
                if is_desc:
                    col_formatted += " DESC"
                idx_dict[idx_key]['key_cols'].append(col_formatted)

        total_indexes = len(idx_dict)
        logger.info(f"Discovered {total_indexes} non-PK Indexes. Generating scripts...")
        print(f"\n[*] Discovered {total_indexes} indexes. Generating SQL files...")
        
        table_idx_queries = defaultdict(list)
        seq_tracker = defaultdict(int)
        
        for (schema, table, original_idx_name), data in idx_dict.items():
            schema_table_key = (data['schema'], data['table'])
            target_table = clean_name(f"{data['schema']}.{data['table']}")

            if use_standard_names:
                prefix = "unci" if data['is_unique'] else "nci"
                clean_tbl_name = data['table'].lower()
                tracker_key = (clean_tbl_name, prefix)
                seq_tracker[tracker_key] += 1
                seq_no = seq_tracker[tracker_key]
                target_index_name = clean_name(f"{prefix}_{clean_tbl_name}_{seq_no}")
            else:
                target_index_name = clean_name(data['index_name'])

            key_cols_joined = ", ".join(data['key_cols'])
            unique_str = "UNIQUE " if data['is_unique'] else ""
            
            pg_query = f"CREATE {unique_str}INDEX {target_index_name} ON {target_table} ({key_cols_joined})"
            if data['include_cols']:
                include_cols_joined = ", ".join(data['include_cols'])
                pg_query += f" INCLUDE ({include_cols_joined})"
            pg_query += ";"
            
            table_idx_queries[schema_table_key].append(pg_query)
            print(f"    > [GENERATED] Index {target_index_name} for {target_table}".ljust(80), end='\r')

        success_count = 0
        for (schema_name, table_name), queries in table_idx_queries.items():
            file_name = f"{schema_name}.{table_name}_indexes.sql".lower()
            sql_content = f"-- Indexes for {schema_name}.{table_name}\n\n" + "\n\n".join(queries) + "\n"
            save_sql_to_file("indexes", file_name, sql_content)
            success_count += len(queries)

        print(f"\n[OK] Index Extraction Concluded. Successfully generated {success_count} index scripts.")
        logger.info("Phase 4: Extraction Concluded Successfully.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Index extraction aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()

def deploy_indexes():
    """Reads all .sql files from the indexes folder and deploys them to PostgreSQL."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    target_dir = os.path.join("exported_sql", db_name, "indexes")

    if not os.path.exists(target_dir):
        print(f"\n [!] Directory not found: {target_dir}")
        print("     Please run Option [1] first to generate the SQL files.")
        return

    sql_files = [f for f in os.listdir(target_dir) if f.endswith('.sql')]
    sql_files.sort()

    if not sql_files:
        print(f"\n [!] No .sql files found in {target_dir}.")
        return

    print(f"\n[*] Discovered {len(sql_files)} SQL files. Initiating sequential deployment...")
    
    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        success_count = 0

        for file_name in sql_files:
            file_path = os.path.join(target_dir, file_name)
            with open(file_path, 'r', encoding='utf-8') as f:
                sql_content = f.read()

            try:
                pg_cur.execute(sql_content)
                pg_conn.commit()
                success_count += 1
                
                print(f"    > [DEPLOYED] Executed: {file_name}".ljust(80), end='\r')
                
            except (psycopg2.errors.DuplicateTable, psycopg2.errors.DuplicateObject) as e:
                pg_conn.rollback()
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [SKIP] Already exists\n{sql_content}")
                print(f"    > [SKIPPED] Exists: {file_name}".ljust(80), end='\r')
                logger.warning(f"[SKIP] Index in {file_name} already exists.")
                
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [FAILED MANUAL REVIEW NEEDED]\n-- Reason: {error_msg}\n\n{sql_content}")
                print(f"    > [FAILED] Check: {file_name}".ljust(80), end='\r')
                logger.error(f"[ERROR] Failed to deploy index in {file_name}. Reason: {error_msg}")
        
        print(f"\n[OK] Deployment Concluded. Processed {success_count} index files.")
        logger.info(f"Phase 4: Deployed {success_count} files to PostgreSQL.")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Index Deployment aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def drop_all_indexes():
    """Drops ALL standalone Indexes in the PostgreSQL database."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    print("\n" + "!"*80)
    print(" [!!!] WARNING: DESTRUCTIVE ACTION [!!!]")
    print(f" This will DROP ALL Standalone Indexes in DB: {db_name}")
    print(" (Primary Keys, Unique Constraints, and Tables will remain intact)")
    print("!"*80)
    
    confirmation = input(f" Type '{db_name}' to confirm: ").strip()
    
    if confirmation != db_name:
        print("\n [X] Confirmation failed. Aborting drop operation.")
        return

    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        
        # Safe query: Selects indexes but EXCLUDES those that are tied to a Constraint (like PK/Unique Constraints)
        drop_query = """
        SELECT schemaname, indexname
        FROM pg_indexes
        WHERE schemaname NOT LIKE 'pg_%'
        AND schemaname != 'information_schema'
        AND indexname NOT IN (
        SELECT conname FROM pg_constraint);
        """
        
        pg_cur.execute(drop_query)
        indexes = pg_cur.fetchall()
        
        if not indexes:
            print("\n [*] No standalone indexes found to drop.")
            return
            
        print(f"\n[*] Found {len(indexes)} standalone indexes. Dropping...")
        success_count = 0
        
        for schema_name, index_name in indexes:
            sql = f"DROP INDEX IF EXISTS {clean_name(schema_name)}.{clean_name(index_name)};"
            try:
                pg_cur.execute(sql)
                success_count += 1
                print(f"    > [DROPPED] Index: {index_name}".ljust(80), end='\r')
            except Exception as e:
                print(f"\n    > [ERROR] Failed to drop {index_name}: {e}")
                
        pg_conn.commit()
        print(f"\n\n [OK] Successfully dropped {success_count} indexes.")
        logger.info(f"Phase 4: Dropped {success_count} indexes from {db_name}.")
        
    except Exception as e:
        if pg_conn: pg_conn.rollback()
        logger.error(f"[ERROR] Index drop operation aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def execute_indexes_migration():
    """Handles Phase 4: Index Migration in separated menu options."""
    logger.info("=== Phase 4: Commencing Index Migration Pipeline ===")
    
    print("\n" + "="*80)
    print(" [?] Select Index Migration Mode:")
    print("     [1] Extract Query Index and Generate .sql files")
    print("     [2] Deploy generated .sql files to destination server")
    print("     [3] [DANGER] Reset Target: Drop ALL Indexes in destination server")
    print("     [0] Return to Main Menu")
    print("="*80)
    
    choice = ""
    while choice not in ['0', '1', '2', '3']:
        choice = input(" Select option [0-3]: ").strip()

    if choice == '1':
        extract_indexes()
    elif choice == '2':
        deploy_indexes()
    elif choice == '3':
        drop_all_indexes()
    elif choice == '0':
        print("\n [*] Returning to Main Menu...")
        return