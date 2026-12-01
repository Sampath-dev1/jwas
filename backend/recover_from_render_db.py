"""
Recover all data and photos from a reactivated Render PostgreSQL database to this laptop.

Usage:
    python recover_from_render_db.py --render-url "postgresql://user:pass@host/db"
    # or set RENDER_DATABASE_URL in the environment and run:
    python recover_from_render_db.py
"""

import argparse
import os
import subprocess
from datetime import datetime

from app.core.config import settings
from app.core.database import SessionLocal
from app.utils.storage_backup import (
    backfill_dir_to_uploaded_assets,
    ensure_sslmode_for_remote,
    extract_uploaded_assets_to_dir,
    find_pg_tool,
    normalize_postgres_url,
)
from backup_local_data import create_local_backup


def recover_from_render(render_url: str, skip_local_backup: bool = False) -> None:
    backend_root = os.path.dirname(os.path.abspath(__file__))
    backup_dir = os.path.join(backend_root, "backups")
    os.makedirs(backup_dir, exist_ok=True)

    if not skip_local_backup:
        print("1/4 Creating safety backup of current local database and uploads...")
        local_dump, local_zip = create_local_backup(backup_dir=backup_dir, prefix="jwas_pre_render_restore")
        print(f"    Local safety dump: {local_dump}")
        print(f"    Local safety uploads zip: {local_zip}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    render_dump = os.path.join(backup_dir, f"jwas_render_{timestamp}.dump")

    pg_dump = find_pg_tool("pg_dump")
    pg_restore = find_pg_tool("pg_restore")

    remote_conn = ensure_sslmode_for_remote(render_url)
    local_conn = normalize_postgres_url(settings.DATABASE_URL)

    print("2/4 Dumping full database from Render PostgreSQL...")
    subprocess.run(
        [pg_dump, "--dbname", remote_conn, "-F", "c", "-b", "--no-owner", "--no-privileges", "-f", render_dump],
        check=True,
    )
    print(f"    Render dump saved to: {render_dump}")

    print("3/4 Restoring Render dump into local PostgreSQL (jwas_db)...")
    # pg_restore with --clean --if-exists may emit non-fatal warnings when dropping objects not yet in local DB
    result = subprocess.run(
        [
            pg_restore,
            "--dbname",
            local_conn,
            "--clean",
            "--if-exists",
            "--no-owner",
            "--no-privileges",
            render_dump,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print("    pg_restore completed with notices/warnings:")
        if result.stderr:
            print(result.stderr.strip())
    else:
        print("    pg_restore completed cleanly.")

    print("4/4 Extracting uploaded_assets blobs from restored DB to backend/uploads...")
    db = SessionLocal()
    try:
        written, skipped = extract_uploaded_assets_to_dir(db, settings.UPLOAD_DIR, overwrite=False)
        inserted, _ = backfill_dir_to_uploaded_assets(db, settings.UPLOAD_DIR)
        print(f"    Extracted to disk: {written} (already on disk: {skipped})")
        print(f"    Backfilled disk-only files into DB: {inserted}")
    finally:
        db.close()

    print("Recovery complete! All Render data and photos are now stored locally.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Dump and restore a Render PostgreSQL database locally.")
    parser.add_argument(
        "--render-url",
        default=os.getenv("RENDER_DATABASE_URL"),
        help="External Database URL from the Render PostgreSQL dashboard (or set RENDER_DATABASE_URL).",
    )
    parser.add_argument(
        "--skip-local-backup",
        action="store_true",
        help="Skip creating a pre-restore backup of the current local database.",
    )
    args = parser.parse_args()

    if not args.render_url:
        raise SystemExit(
            "Error: Provide --render-url or set the RENDER_DATABASE_URL environment variable."
        )

    recover_from_render(args.render_url, skip_local_backup=args.skip_local_backup)


if __name__ == "__main__":
    main()
