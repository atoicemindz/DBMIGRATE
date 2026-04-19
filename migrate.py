import os
import pymssql
import psycopg2
from psycopg2.extras import execute_batch
from dotenv import load_dotenv

# Memuat variabel dari file .env
load_dotenv()

def get_connections():
    """Menginisialisasi koneksi ke kedua database."""
    ms_conn = pymssql.connect(
        server=os.getenv('MSSQL_HOST'),
        port=os.getenv('MSSQL_PORT'),
        user=os.getenv('MSSQL_USER'),
        password=os.getenv('MSSQL_PASS'),
        database=os.getenv('MSSQL_DB')
    )
    
    pg_conn = psycopg2.connect(
        host=os.getenv('PG_HOST'),
        port=os.getenv('PG_PORT'),
        user=os.getenv('PG_USER'),
        password=os.getenv('PG_PASS'),
        database=os.getenv('PG_DB')
    )
    return ms_conn, pg_conn

def migrate_table(table_name):
    """Proses migrasi data per tabel dengan Batch Streaming."""
    ms_conn, pg_conn = get_connections()
    batch_size = 1000
    
    try:
        ms_cur = ms_conn.cursor()
        pg_cur = pg_conn.cursor()

        # Ambil metadata kolom
        ms_cur.execute(f"SELECT TOP 0 * FROM {table_name}")
        columns = [col[0] for col in ms_cur.description]
        
        # Build SQL Query
        col_names = ",".join([f'"{c.lower()}"' for c in columns])
        placeholders = ",".join(["%s"] * len(columns))
        insert_sql = f"INSERT INTO {table_name.lower()} ({col_names}) VALUES ({placeholders})"

        print(f"[*] Migrating {table_name}...")
        
        # Eksekusi SELECT data asli
        ms_cur.execute(f"SELECT * FROM {table_name}")
        
        total = 0
        while True:
            rows = ms_cur.fetchmany(batch_size)
            if not rows:
                break
            
            execute_batch(pg_cur, insert_sql, rows)
            pg_conn.commit()
            total += len(rows)
            print(f"    > {total} rows synced...", end='\r')

        print(f"\n[OK] Selesai: {total} baris dipindahkan.")

    except Exception as e:
        print(f"\n[ERROR] Gagal pada tabel {table_name}: {e}")
    finally:
        ms_conn.close()
        pg_conn.close()

if __name__ == "__main__":
    # Ganti dengan nama tabel nyata di MSSQL untuk test pertama
    migrate_table("NAMA_TABEL_TEST")