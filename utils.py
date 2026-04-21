import logging
import sys

def setup_logging():
    """Mengatur logging ke file dan console"""
    logger = logging.getLogger("migration_logger")
    logger.setLevel(logging.INFO)

    # Format log: Waktu - Level - Pesan
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    # Handler 1: Menulis ke file (migration.log)
    file_handler = logging.FileHandler("migration.log", encoding='utf-8')
    file_handler.setFormatter(formatter)

    # Handler 2: Menampilkan di layar terminal
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    # Tambahkan handler ke logger
    if not logger.handlers:
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    return logger
def clean_name(name):
    """
    Mengubah nama menjadi lowercase dan membungkusnya dengan kutip ganda.
    Jika ada skema (contoh: mgr.cf_sys_spec), akan diubah menjadi "mgr"."cf_sys_spec"
    Juga berfungsi untuk nama kolom biasa: 'NamaKolom' -> '"namakolom"'
    """
    if not name: 
        return ""
    
    # Deteksi jika ada pemisah titik (skema.tabel)
    if "." in name:
        parts = name.split(".")
        # Bersihkan masing-masing bagian lalu gabungkan kembali dengan titik
        return ".".join([f'"{p.lower().strip()}"' for p in parts])
    else:
        # Jika tidak ada titik (hanya nama biasa)
        return f'"{name.lower().strip()}"'

def format_columns(col_list):
    """Mengubah list nama kolom menjadi string yang dipisahkan koma"""
    return ", ".join([clean_name(col) for col in col_list])
