import pymssql
import psycopg2
from collections import defaultdict

import config
from utils import clean_name, setup_logging, save_sql_to_file

logger = setup_logging()

def migrate_primary_keys():
    """Extracts Primary Key metadata from MSSQL and applies them to PostgreSQL."""
    logger.info("=== Phase 3A: Commencing Primary Key Constraint Migration ===")
    
    ms_conn = None
    pg_conn = None
    
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        pg_conn = psycopg2.connect(**config.get_pg_config())
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()
        
        # Query to extract all Primary Keys and their ordered columns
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
        
        logger.info("Extracting Primary Key metadata from source database...")
        ms_cur.execute(pk_query)
        rows = ms_cur.fetchall()
        
        # Group columns by constraint to handle composite primary keys
        pk_dict = defaultdict(list)
        for row in rows:
            schema_name, table_name, column_name, pk_name = row
            target_schema = 'public' if schema_name.lower() == 'dbo' else schema_name
            key = (target_schema, table_name, pk_name)
            pk_dict[key].append(column_name)
            
        total_pks = len(pk_dict)
        logger.info(f"Discovered {total_pks} Primary Key constraints. Initiating translation...")
        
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
            sql_content_base = f"-- Primary Key for {schema}.{table}\n\n"
            final_sql_content = ""
            
            try:
                pg_cur.execute(pg_query)
                pg_conn.commit()
                success_count += 1
                print(f"    > [SUCCESS] Applied PK for {target_table}".ljust(80), end='\r')
                final_sql_content = sql_content_base + f"-- [SUCCESS]\n{pg_query}\n"
            except psycopg2.errors.InvalidTableDefinition as e:
                pg_conn.rollback()
                logger.warning(f"\n[SKIP] Primary Key for {target_table} might already exist or data violates uniqueness.")
                final_sql_content = sql_content_base + f"-- [SKIP] Already exists or violates uniqueness\n-- {pg_query}\n"
            except Exception as e:
                pg_conn.rollback()
                logger.error(f"\n[ERROR] Failed to apply PK for {target_table}. Reason: {e}")
                error_msg = str(e).strip().replace('\n', ' | ')
                final_sql_content = sql_content_base + f"-- [FAILED MANUAL REVIEW NEEDED] Reason: {error_msg}\n{pg_query}\n"

            save_sql_to_file("keys/primary_keys", file_name, final_sql_content)

        print(f"\n[OK] PK Migration Concluded. Successfully applied {success_count}/{total_pks} constraints.")
        logger.info("=== Phase 3A Concluded Successfully ===")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Primary Key migration aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()
        if pg_conn: pg_conn.close()

def migrate_foreign_keys():
    """Extracts Foreign Key relationships from MSSQL and applies them to PostgreSQL."""
    logger.info("=== Phase 3B: Commencing Foreign Key Constraint Migration ===")
    
    ms_conn = None
    pg_conn = None
    
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        pg_conn = psycopg2.connect(**config.get_pg_config())
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()
        
        # Highly specific query to map relationships between parent and referenced tables
        fk_query = """
        SELECT 
            fk.name AS fk_name,
            sch1.name AS schema_name,
            tab1.name AS table_name,
            col1.name AS column_name,
            sch2.name AS ref_schema_name,
            tab2.name AS ref_table_name,
            col2.name AS ref_column_name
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
        
        logger.info("Extracting Foreign Key metadata from source database...")
        ms_cur.execute(fk_query)
        rows = ms_cur.fetchall()
        
        # Group by constraint to handle composite foreign keys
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

        total_fks = len(fk_dict)
        logger.info(f"Discovered {total_fks} Foreign Key constraints. Initiating translation...")
        
        table_fk_queries = defaultdict(list)
        success_count = 0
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

            try:
                pg_cur.execute(pg_query)
                pg_conn.commit()
                success_count += 1
                table_fk_queries[schema_table_key].append(f"-- [SUCCESS]\n{pg_query}")
                print(f"    > [SUCCESS] Applied FK for {target_table} -> {ref_table}".ljust(80), end='\r')
            except psycopg2.errors.DuplicateObject as e:
                pg_conn.rollback()
                table_fk_queries[schema_table_key].append(f"-- [SKIP] Already exists\n-- {pg_query}")
                logger.warning(f"\n[SKIP] Foreign Key {target_fk_name} already exists.")
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                table_fk_queries[schema_table_key].append(f"-- [FAILED MANUAL REVIEW NEEDED] Reason: {error_msg}\n{pg_query}")
                logger.error(f"\n[ERROR] Failed to apply FK {target_fk_name}. Reason: {e}")
                
        for (schema, table), queries in table_fk_queries.items():
            file_name = f"{schema}.{table}_fk.sql".lower()
            sql_content = f"-- Foreign Keys for {schema}.{table}\n\n" + "\n\n".join(queries) + "\n"
            save_sql_to_file("keys/foreign_keys", file_name, sql_content)

        print(f"\n[OK] FK Migration Concluded. Successfully applied {success_count}/{total_fks} constraints.")
        logger.info("=== Phase 3B Concluded Successfully ===")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Foreign Key migration aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()
        if pg_conn: pg_conn.close()

def execute_keys_migration():
    """Orchestrates the migration of Primary and Foreign Keys."""
    logger.info("=== Commencing Phase 3: Constraint Migration ===")
    migrate_primary_keys()
    migrate_foreign_keys()
    logger.info("=== Phase 3: Constraint Migration Concluded ===")
    print("\n\n[COMPLETED] The constraint migration sequence has been successfully concluded.")