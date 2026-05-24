# MSSQL to Postgres Data Migration

Tool sederhana untuk migrasi data dari MSSQL ke PostgreSQL menggunakan Python.

## Cara Install
1. `python -m venv .venv`
2. `.venv\Scripts\activate`
3. `pip install -r requirements.txt`
4. Sesuaikan konfigurasi di file `.env`

## Cara Menjalankan
`python migrate.py`

##  query re-create dbase postgres
SELECT pg_terminate_backend(pg_stat_activity.pid)
FROM pg_stat_activity
WHERE pg_stat_activity.datname = 'SURYAMAS'
AND pid <> pg_backend_pid();

-- Hapus database
DROP DATABASE "SURYAMAS";

-- Buat kembali database kosong
CREATE DATABASE "SURYAMAS";

##  query get struckture table 
SELECT column_name, data_type, character_maximum_length, is_nullable
FROM information_schema.columns
WHERE table_schema = 'mgr' -- ganti dengan schema kamu
AND table_name = 'rl_sales';

##  query get constraint
SELECT * FROM information_schema.table_constraints 
WHERE table_name = 'rl_sales';

##  query drop all PK & FK
DO $$
DECLARE
    v_rec RECORD;
BEGIN
    -- ==========================================
    -- FASE 1: MENGHAPUS SEMUA FOREIGN KEYS (FK)
    -- ==========================================
    RAISE NOTICE '--- MEMULAI DROP FOREIGN KEY ---';
    FOR v_rec IN 
        SELECT 
            n.nspname AS schema_name, 
            c.relname AS table_name, 
            co.conname AS constraint_name
        FROM pg_constraint co
        JOIN pg_class c ON c.oid = co.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE co.contype = 'f' 
          AND n.nspname = 'mgr' -- Ganti 'public' jika Anda menggunakan schema lain
    LOOP
        EXECUTE 'ALTER TABLE ' || quote_ident(v_rec.schema_name) || '.' || quote_ident(v_rec.table_name) || 
                ' DROP CONSTRAINT ' || quote_ident(v_rec.constraint_name) || ' CASCADE;';
        RAISE NOTICE 'Berhasil menghapus FK: % pada tabel %.%', v_rec.constraint_name, v_rec.schema_name, v_rec.table_name;
    END LOOP;

    -- ==========================================
    -- FASE 2: MENGHAPUS SEMUA PRIMARY KEYS (PK)
    -- ==========================================
    RAISE NOTICE '--- MEMULAI DROP PRIMARY KEY ---';
    FOR v_rec IN 
        SELECT 
            n.nspname AS schema_name, 
            c.relname AS table_name, 
            co.conname AS constraint_name
        FROM pg_constraint co
        JOIN pg_class c ON c.oid = co.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE co.contype = 'p' 
          AND n.nspname = 'mgr'
    LOOP
        EXECUTE 'ALTER TABLE ' || quote_ident(v_rec.schema_name) || '.' || quote_ident(v_rec.table_name) || 
                ' DROP CONSTRAINT ' || quote_ident(v_rec.constraint_name) || ' CASCADE;';
        RAISE NOTICE 'Berhasil menghapus PK: % pada tabel %.%', v_rec.constraint_name, v_rec.schema_name, v_rec.table_name;
    END LOOP;
    
    RAISE NOTICE '✅ EKSEKUSI SELESAI: Seluruh FK dan PK di schema public telah bersih!';
END;
$$;

##  query drop all indexes postgres
DO $$ 
DECLARE 
    r RECORD;
BEGIN 
    FOR r IN (
        SELECT 
            n.nspname AS schema_name, 
            i.relname AS index_name
        FROM pg_class i
        JOIN pg_index idx ON i.oid = idx.indexrelid
        JOIN pg_class t ON idx.indrelid = t.oid
        JOIN pg_namespace n ON i.relnamespace = n.oid
        WHERE n.nspname = 'public' -- Hanya mencari di skema public
          AND idx.indisprimary = false -- KECUALIKAN Primary Key
          AND NOT EXISTS (
              -- KECUALIKAN Index yang terikat pada Constraint (misal: aturan otomatis sistem)
              SELECT 1 FROM pg_depend d 
              WHERE d.objid = i.oid AND d.deptype = 'i'
          )
    ) 
    LOOP 
        RAISE NOTICE 'Dropping index: %', r.index_name;
        EXECUTE format('DROP INDEX IF EXISTS %I.%I CASCADE;', r.schema_name, r.index_name);
    END LOOP; 
END $$;

##  list table names & rows mssql
SELECT 
    s.name AS SchemaName,
    t.name AS TableName,
    p.rows AS TotalRows
FROM 
    sys.tables t
INNER JOIN 
    sys.schemas s ON t.schema_id = s.schema_id
INNER JOIN 
    sys.partitions p ON t.object_id = p.object_id
WHERE 
    p.index_id IN (0, 1) -- 0 = Heap (tabel tanpa primary key), 1 = Clustered (tabel dengan primary key)
ORDER BY 
    p.rows DESC, t.name;
