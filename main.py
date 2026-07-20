import sys
from utils import setup_logging, check_connections
from migrate_schema import execute_create_tables
from migrate_data import execute_global_migration, execute_sequence_sync
from migrate_keys import execute_keys_migration
from migrate_indexes import execute_indexes_migration
from migrate_triggers import execute_triggers_migration
from migrate_sp import execute_sp_migration

logger = setup_logging()

def display_menu():
    """Displays the interactive migration console menu."""
    print("\n" + "="*80)
    print("   ENTERPRISE DATABASE MIGRATION UTILITY - SYSTEM CONSOLE")
    print("="*80)
    print(" [1] Verify Database Connectivity (Pre-flight Check)")
    print(" [2] Migrate Table Structures")
    print(" [3] Migrate Data & Synchronize Sequences")
    print(" [4] Migrate Primary & Foreign Keys")
    print(" [5] Migrate Indexes")
    print(" [6] Migrate Triggers")
    print(" [7] Migrate Stored Procedures")
    print(" [0] Exit Application")
    print("="*80)

def main():
    while True:
        display_menu()
        choice = input(" Select an operational phase [0-7]: ").strip()

        if choice == '1':
            logger.info("User initiated: Manual Connection Verification.")
            print("\n[*] Starting diagnostic sequence...")
            check_connections()

        elif choice == '2':
            logger.info("User initiated Phase 1: Structural Migration.")
            if check_connections():
                execute_create_tables()

        elif choice == '3':
            logger.info("User initiated Phase 2: Data Migration.")
            if check_connections():
                execute_global_migration()
                execute_sequence_sync()

        elif choice == '4':
            logger.info("User initiated Phase 3: Key Constraints Migration.")
            if check_connections():
                execute_keys_migration()

        elif choice == '5':
            logger.info("User initiated Phase 4: Indexes Migration.")
            if check_connections():
                execute_indexes_migration()

        elif choice in ['6']:
            logger.info("User initiated Phase 6: Trigger Extraction.")
            if check_connections():
                execute_triggers_migration()

        elif choice == '7': # ---> TAMBAHAN HANDLER BARU
            logger.info("User initiated Phase 7: Stored Procedure Migration.")
            if check_connections():
                execute_sp_migration()

        elif choice == '0':
            print("\n Shutting down migration utility. Goodbye!")
            logger.info("Application terminated by user.")
            sys.exit(0)

        else:
            print("\n [X] Invalid selection. Please provide a valid operational code (0-6).")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n [!] Process interrupted by user. Exiting...")
        sys.exit(0)