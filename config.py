import os
from dotenv import load_dotenv

# Fungsi ini akan mencari file .env dan memasukkan isinya ke environment variable sistem
load_dotenv()

def get_ms_config():
    """Mengambil config MSSQL dari environment variable"""
    return {
        'server': os.getenv('MSSQL_HOST'),
        'port': int(os.getenv('MSSQL_PORT', 1433)), # default 1433 jika tidak ada
        'user': os.getenv('MSSQL_USER'),
        'password': os.getenv('MSSQL_PASS'),
        'database': os.getenv('MSSQL_DB'),
        'autocommit': True
    }

def get_pg_config():
    """Mengambil config PostgreSQL dari environment variable"""
    return {
        'host': os.getenv('PG_HOST'),
        'port': int(os.getenv('PG_PORT', 5432)), # default 5432 jika tidak ada
        'user': os.getenv('PG_USER'),
        'password': os.getenv('PG_PASS'),
        'database': os.getenv('PG_DB')
    }