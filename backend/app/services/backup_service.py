"""Automatic catalog snapshot and rolling local backup service."""

import glob
import logging
import os
import threading
from typing import Optional

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.core.config import settings
from backup_local_data import create_local_backup
from catalog_snapshot import DEFAULT_DATA_DIR, export_catalog

logger = logging.getLogger(__name__)

_PG_BACKUP_LOCK = threading.Lock()
_DEFAULT_KEEP_AUTO_BACKUPS = 5


def _prune_old_backups(target_dir: str, pattern: str, keep: int) -> None:
    """Keep only the `keep` newest files matching `pattern` in `target_dir`."""
    files = sorted(glob.glob(os.path.join(target_dir, pattern)), reverse=True)
    for old_file in files[keep:]:
        try:
            os.remove(old_file)
        except OSError as exc:
            logger.warning("Failed to remove old backup %s: %s", old_file, exc)


def sync_catalog_snapshot(
    db: Session,
    upload_dir: Optional[str] = None,
    data_dir: Optional[str] = None,
) -> Optional[dict]:
    """Export all catalog and product details to catalog_snapshot.json and data/uploads."""
    try:
        return export_catalog(
            db,
            upload_dir or settings.UPLOAD_DIR,
            data_dir=data_dir or DEFAULT_DATA_DIR,
        )
    except Exception:
        logger.exception("Automatic catalog snapshot export failed")
        return None


def run_rolling_pg_backup(
    backup_dir: Optional[str] = None,
    keep: int = _DEFAULT_KEEP_AUTO_BACKUPS,
) -> Optional[tuple[str, str]]:
    """Create a rolling PostgreSQL + uploads backup if PostgreSQL is configured."""
    db_url = (settings.DATABASE_URL or "").strip().lower()
    if not (db_url.startswith("postgresql") or db_url.startswith("postgres://")):
        return None

    backend_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    target_dir = backup_dir or os.path.join(backend_root, "backups")

    with _PG_BACKUP_LOCK:
        try:
            dump_path, zip_path = create_local_backup(backup_dir=target_dir, prefix="jwas_auto")
            _prune_old_backups(target_dir, "jwas_auto_*.dump", keep)
            _prune_old_backups(target_dir, "jwas_auto_uploads_*.zip", keep)
            return (dump_path, zip_path)
        except Exception:
            logger.exception("Automatic PostgreSQL local backup failed")
            return None


def trigger_product_backup(
    db: Session,
    background_tasks: Optional[BackgroundTasks] = None,
) -> Optional[dict]:
    """
    Immediately update the catalog snapshot with full product details, and
    schedule a rolling PostgreSQL + uploads backup in the background.
    """
    summary = sync_catalog_snapshot(db)
    if background_tasks is not None:
        background_tasks.add_task(run_rolling_pg_backup)
    return summary
