import os
import pymssql
import psycopg2
from collections import defaultdict

import config
from utils import clean_name, setup_logging, save_sql_to_file

logger = setup_logging()

def execute_sql_folder(subfolder, label):
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    target_dir = os.path.join("exported_sql", db_name, subfolder)

    if not os.path.exists(target_dir):
        print(f"\n [!] Directory not found: {target_dir}. Skipping {label} deploy.")
        return

    sql_files = [f for f in os.listdir(target_dir) if f.endswith('.sql')]
    sql_files.sort()

    if not sql_files:
        print(f"\n [*] No SQL files found for {label}.")
        return

    print(f"\n[*] Deploying {len(sql_files)} {label} files...")
    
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
            except psycopg2.errors.DuplicateObject:
                pg_conn.rollback()
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [SKIP] Constraint Already Exists\n{sql_content}")
                print(f"    > [SKIPPED] Exists: {file_name}".ljust(80), end='\r')
                logger.warning(f"[SKIP] Constraint in {file_name} already exists.")
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(f"-- [FAILED MANUAL REVIEW NEEDED]\n-- Reason: {error_msg}\n\n{sql_content}")
                print(f"    > [FAILED] Check: {file_name}".ljust(80), end='\r')
                logger.error(f"[ERROR] Failed to deploy key in {file_name}. Reason: {error_msg}")
                
        print(f"\n    > Deployed {success_count}/{len(sql_files)} {label} files.")
    except Exception as e:
        logger.error(f"[ERROR] Failed deploying {label}: {e}")
    finally:
        if pg_conn: pg_conn.close()

def deploy_keys():
    """Deploys .sql files from both keys/primary_keys and keys/foreign_keys."""
    logger.info("Starting Key Deployment to PostgreSQL...")
    execute_sql_folder("keys/primary_keys", "Primary Keys")
    execute_sql_folder("keys/foreign_keys", "Foreign Keys")
    print("\n[OK] Keys Deployment Sequence Concluded.")

def extract_pks():
    print("\n[*] Extracting Primary Keys...")
    ms_conn = None
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()
        
        pk_query = """
        SELECT 
            s.name AS schema_name, 
            t.name AS table_name, 
            c.name AS column_name, 
            i.name AS pk_name
        FROM sys.indexes i
        JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c ON ic.object_id = c.object_id AND c.column_id = ic.column_id
        JOIN sys.tables t ON i.object_id = t.object_id
        JOIN sys.schemas s ON t.schema_id = s.schema_id
        WHERE i.is_primary_key = 1 AND t.is_ms_shipped = 0
        ORDER BY s.name, t.name, ic.key_ordinal;
        """
        ms_cur.execute(pk_query)
        rows = ms_cur.fetchall()
        
        pk_dict = defaultdict(list)
        for row in rows:
            schema_name, table_name, column_name, pk_name = row
            target_schema = 'public' if schema_name.lower() == 'dbo' else schema_name
            key = (target_schema, table_name, pk_name)
            pk_dict[key].append(column_name)
            
        success_count = 0
        pk_counter = defaultdict(int)
        for (schema, table, pk_name), columns in pk_dict.items():
            pk_counter[table] += 1
            seqno = pk_counter[table]
            target_table = clean_name(f"{schema}.{table}")
            target_pk_name = clean_name(f"pk_{table}_{seqno}")
            formatted_cols = ", ".join([clean_name(col) for col in columns])
            
            pg_query = f"ALTER TABLE {target_table} ADD CONSTRAINT {target_pk_name} PRIMARY KEY ({formatted_cols});"
            file_name = f"{schema}.{table}_pk.sql".lower()
            sql_content = f"-- Primary Key for {schema}.{table}\n\n{pg_query}\n"
            
            save_sql_to_file("keys/primary_keys", file_name, sql_content)
            success_count += 1
            print(f"    > [GENERATED] PK Template for {target_table}".ljust(80), end='\r')
            
        print(f"\n    > Extracted {success_count} Primary Keys.")
    except Exception as e:
        logger.error(f"[ERROR] PK Extraction failed: {e}")
    finally:
        if ms_conn: ms_conn.close()

def extract_fks():
    print("\n[*] Extracting Foreign Keys...")
    ms_conn = None
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        ms_cur = ms_conn.cursor()
        
        fk_query = """
        SELECT 
            fk.name AS fk_name, sch1.name AS schema_name, tab1.name AS table_name, col1.name AS column_name,
            sch2.name AS ref_schema_name, tab2.name AS ref_table_name, col2.name AS ref_column_name
        FROM sys.foreign_keys fk
        INNER JOIN sys.foreign_key_columns fkc ON fk.object_id = fkc.constraint_object_id
        INNER JOIN sys.tables tab1 ON fkc.parent_object_id = tab1.object_id
        INNER JOIN sys.schemas sch1 ON tab1.schema_id = sch1.schema_id
        INNER JOIN sys.columns col1 ON fkc.parent_object_id = col1.object_id AND fkc.parent_column_id = col1.column_id
        INNER JOIN sys.tables tab2 ON fkc.referenced_object_id = tab2.object_id
        INNER JOIN sys.schemas sch2 ON tab2.schema_id = sch2.schema_id
        INNER JOIN sys.columns col2 ON fkc.referenced_object_id = col2.object_id AND fkc.referenced_column_id = col2.column_id
        WHERE tab1.is_ms_shipped = 0 AND tab2.is_ms_shipped = 0
        ORDER BY sch1.name, tab1.name, fk.name, fkc.constraint_column_id;
        """
        ms_cur.execute(fk_query)
        rows = ms_cur.fetchall()
        
        fk_dict = defaultdict(lambda: {'cols': [], 'ref_cols': [], 'schema': '', 'table': '', 'ref_schema': '', 'ref_table': ''})
        for row in rows:
            fk_name, schema, table, col, ref_schema, ref_table, ref_col = row
            target_schema = 'public' if schema.lower() == 'dbo' else schema
            target_ref_schema = 'public' if ref_schema.lower() == 'dbo' else ref_schema
            
            fk_dict[fk_name]['schema'] = target_schema
            fk_dict[fk_name]['table'] = table
            fk_dict[fk_name]['ref_schema'] = target_ref_schema
            fk_dict[fk_name]['ref_table'] = ref_table
            fk_dict[fk_name]['cols'].append(clean_name(col))
            fk_dict[fk_name]['ref_cols'].append(clean_name(ref_col))

        table_fk_queries = defaultdict(list)
        fk_counter = defaultdict(int)
        
        for fk_name, data in fk_dict.items():
            current_table = data['table']
            fk_counter[current_table] += 1
            seqno = fk_counter[current_table]
            schema_table_key = (data['schema'], current_table)
            
            target_table = clean_name(f"{data['schema']}.{current_table}")
            ref_table = clean_name(f"{data['ref_schema']}.{data['ref_table']}")
            target_fk_name = clean_name(f"fk_{current_table}_{seqno}")
            
            cols_joined = ", ".join(data['cols'])
            ref_cols_joined = ", ".join(data['ref_cols'])
            
            pg_query = f"ALTER TABLE {target_table} ADD CONSTRAINT {target_fk_name} FOREIGN KEY ({cols_joined}) REFERENCES {ref_table} ({ref_cols_joined});"
            table_fk_queries[schema_table_key].append(pg_query)
            print(f"    > [GENERATED] FK Template for {target_table} -> {ref_table}".ljust(80), end='\r')

        success_count = 0
        for (schema, table), queries in table_fk_queries.items():
            file_name = f"{schema}.{table}_fk.sql".lower()
            sql_content = f"-- Foreign Keys for {schema}.{table}\n\n" + "\n\n".join(queries) + "\n"
            save_sql_to_file("keys/foreign_keys", file_name, sql_content)
            success_count += len(queries)
            
        print(f"\n    > Extracted {success_count} Foreign Keys.")
    except Exception as e:
        logger.error(f"[ERROR] FK Extraction failed: {e}")
    finally:
        if ms_conn: ms_conn.close()

def extract_keys():
    """Extracts both PK and FK from MSSQL and generates .sql files."""
    logger.info("Starting Key Extraction from MSSQL...")
    extract_pks()
    extract_fks()
    print("\n[OK] Keys Extraction Concluded. Files are saved in 'exported_sql/.../keys/'")

def drop_keys():
    """Drops ALL Primary and Foreign keys in the PostgreSQL database."""
    pg_cfg = config.get_pg_config()
    db_name = pg_cfg.get('database', pg_cfg.get('dbname', 'unknown_db'))
    
    print("\n" + "!"*80)
    print(" [!!!] WARNING: DESTRUCTIVE ACTION [!!!]")
    print(f" This will DROP ALL Primary and Foreign Keys in DB: {db_name}")
    print(" (Tables and Data will remain intact)")
    print("!"*80)
    
    confirmation = input(f" Type '{db_name}' to confirm: ").strip()
    
    if confirmation != db_name:
        print("\n [X] Confirmation failed. Aborting drop operation.")
        return

    pg_conn = None
    try:
        pg_conn = psycopg2.connect(**pg_cfg)
        pg_cur = pg_conn.cursor()
        
        # Query to find all FK ('f') and PK ('p') constraints
        # Ordered by type 'f' (Foreign Keys) first, because we must drop FKs before PKs
        drop_query = """
        SELECT 
            n.nspname AS schema_name,
            c.relname AS table_name,
            con.conname AS constraint_name,
            con.contype
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname NOT LIKE 'pg_%' 
        AND n.nspname != 'information_schema'
        AND con.contype IN ('p', 'f')
        ORDER BY CASE WHEN con.contype = 'f' THEN 1 ELSE 2 END; 
        """
        
        pg_cur.execute(drop_query)
        constraints = pg_cur.fetchall()
        
        if not constraints:
            print("\n [*] No Primary or Foreign Keys found to drop.")
            return
            
        print(f"\n[*] Found {len(constraints)} constraints. Dropping...")
        success_count = 0
        
        for schema_name, table_name, constraint_name, contype in constraints:
            ctype_name = "Foreign Key" if contype == 'f' else "Primary Key"
            sql = f"ALTER TABLE {clean_name(schema_name)}.{clean_name(table_name)} DROP CONSTRAINT {clean_name(constraint_name)};"
            
            try:
                pg_cur.execute(sql)
                success_count += 1
                print(f"    > [DROPPED] {ctype_name}: {constraint_name}".ljust(80), end='\r')
            except Exception as e:
                print(f"\n    > [ERROR] Failed to drop {constraint_name}: {e}")
                
        pg_conn.commit()
        print(f"\n\n [OK] Successfully dropped {success_count} constraints.")
        logger.info(f"Phase 3: Dropped {success_count} constraints from {db_name}.")
        
    except Exception as e:
        if pg_conn: pg_conn.rollback()
        logger.error(f"[ERROR] Constraint drop operation aborted: {e}")
    finally:
        if pg_conn: pg_conn.close()

def execute_keys_migration():
    """Orchestrates the migration of Primary and Foreign Keys."""
    logger.info("=== Commencing Phase 3: Constraint Migration ===")
    print("\n" + "="*80)
    print(" [?] Select Constraint Migration Mode:")
    print("     [1] Extract Keys and Generate .sql files")
    print("     [2] Deploy generated .sql files to destination server")
    print("     [3] Reset Target: [DANGER] Drop ALL Primary & Foreign Keys in destination Server")
    print("     [0] Return to Main Menu")
    print("="*80)
    
    choice = ""
    while choice not in ['0', '1', '2', '3']:
        choice = input(" Select option [0-3]: ").strip()

    if choice == '1':
        extract_keys()
    elif choice == '2':
        deploy_keys()
    elif choice == '3':
        drop_keys()
    elif choice == '0':
        print("\n [*] Returning to Main Menu...")
        return
