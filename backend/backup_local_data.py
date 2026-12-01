"""Create a complete local backup of the JWAS PostgreSQL database and uploads folder."""

import os
import subprocess
import zipfile
from datetime import datetime

from app.core.config import settings
from app.utils.storage_backup import find_pg_tool, normalize_postgres_url


def create_local_backup(backup_dir: str | None = None, prefix: str = "jwas_local") -> tuple[str, str]:
    """
    Dump settings.DATABASE_URL with pg_dump (-F c) and archive settings.UPLOAD_DIR into a zip.
    Returns (dump_path, zip_path).
    """
    backend_root = os.path.dirname(os.path.abspath(__file__))
    target_dir = backup_dir or os.path.join(backend_root, "backups")
    os.makedirs(target_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dump_path = os.path.join(target_dir, f"{prefix}_{timestamp}.dump")
    zip_path = os.path.join(target_dir, f"{prefix}_uploads_{timestamp}.zip")

    pg_dump = find_pg_tool("pg_dump")
    db_url = normalize_postgres_url(settings.DATABASE_URL)

    subprocess.run(
        [pg_dump, "--dbname", db_url, "-F", "c", "-b", "-f", dump_path],
        check=True,
    )

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if os.path.isdir(settings.UPLOAD_DIR):
            for fname in sorted(os.listdir(settings.UPLOAD_DIR)):
                fpath = os.path.join(settings.UPLOAD_DIR, fname)
                if os.path.isfile(fpath):
                    zf.write(fpath, arcname=fname)

    return (dump_path, zip_path)


if __name__ == "__main__":
    dump_file, uploads_zip = create_local_backup()
    print(f"Database dump saved: {dump_file}")
    print(f"Uploads archive saved: {uploads_zip}")
