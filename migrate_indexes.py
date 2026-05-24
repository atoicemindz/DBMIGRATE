import pymssql
import psycopg2
from collections import defaultdict

import config
from utils import clean_name, setup_logging, save_sql_to_file

logger = setup_logging()

def execute_indexes_migration():
    """Extracts Index metadata from MSSQL and applies them to PostgreSQL."""
    logger.info("=== Phase 4: Commencing Index Migration ===")
    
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
    pg_conn = None
    
    try:
        ms_conn = pymssql.connect(**config.get_ms_config())
        pg_conn = psycopg2.connect(**config.get_pg_config())
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()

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
        logger.info(f"Discovered {total_indexes} non-PK Indexes. Initiating translation...")
        
        table_idx_queries = defaultdict(list)
        success_count = 0
        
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

                raw_target_index_name = f"{prefix}_{clean_tbl_name}_{seq_no}"
                target_index_name = clean_name(raw_target_index_name)
            else:
                target_index_name = clean_name(data['index_name'])
            # -----------------------------------

            key_cols_joined = ", ".join(data['key_cols'])
            unique_str = "UNIQUE " if data['is_unique'] else ""
            
            pg_query = f"CREATE {unique_str}INDEX {target_index_name} ON {target_table} ({key_cols_joined})"
            
            if data['include_cols']:
                include_cols_joined = ", ".join(data['include_cols'])
                pg_query += f" INCLUDE ({include_cols_joined})"
            
            pg_query += ";"
            
            try:
                pg_cur.execute(pg_query)
                pg_conn.commit()
                success_count += 1
                table_idx_queries[schema_table_key].append(f"-- [SUCCESS]\n{pg_query}")
                print(f"    > [SUCCESS] Created Index {target_index_name}".ljust(80), end='\r')
            except (psycopg2.errors.DuplicateTable, psycopg2.errors.DuplicateObject) as e:
                pg_conn.rollback()
                table_idx_queries[schema_table_key].append(f"-- [SKIP] Already exists\n-- {pg_query}")
                logger.warning(f"\n[SKIP] Index {target_index_name} already exists.")
            except Exception as e:
                pg_conn.rollback()
                error_msg = str(e).strip().replace('\n', ' | ')
                table_idx_queries[schema_table_key].append(f"-- [FAILED MANUAL REVIEW NEEDED] Reason: {error_msg}\n{pg_query}")
                logger.error(f"\n[ERROR] Failed to create Index {target_index_name} on {target_table}. Reason: {e}")
        for (schema_name, table_name), queries in table_idx_queries.items():
            file_name = f"{schema_name}.{table_name}_indexes.sql".lower()
            sql_content = f"-- Indexes for {schema_name}.{table_name}\n\n" + "\n\n".join(queries) + "\n"
            save_sql_to_file("indexes", file_name, sql_content)

        print(f"\n[OK] Index Migration Concluded. Successfully applied {success_count}/{total_indexes} indexes.")
        logger.info("=== Phase 4 Concluded Successfully ===")

    except Exception as e:
        logger.error(f"[CRITICAL ERROR] Index migration aborted: {e}")
    finally:
        if ms_conn: ms_conn.close()
        if pg_conn: pg_conn.close()

if __name__ == "__main__":
    execute_indexes_migration()