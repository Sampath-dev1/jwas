"""Shared helpers for database backups, asset persistence, and Render DB recovery."""

import glob
import mimetypes
import os
import shutil
from typing import Optional
from urllib.parse import urlparse, urlunparse

from sqlalchemy.orm import Session

from app.models.models import UploadedAsset


def normalize_postgres_url(db_url: str) -> str:
    """Convert Render-style postgres:// URLs into postgresql:// for SQLAlchemy and pg tools."""
    cleaned = db_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql://" + cleaned[len("postgres://"):]
    return cleaned


def ensure_sslmode_for_remote(db_url: str) -> str:
    """Append sslmode=require for non-local PostgreSQL URLs if not already set."""
    parsed = urlparse(normalize_postgres_url(db_url))
    host = (parsed.hostname or "").lower()
    if host in ("", "localhost", "127.0.0.1"):
        return normalize_postgres_url(db_url)
    query = parsed.query
    if "sslmode=" in query:
        return urlunparse(parsed)
    new_query = f"{query}&sslmode=require" if query else "sslmode=require"
    return urlunparse(parsed._replace(query=new_query))


def find_pg_tool(tool_name: str) -> str:
    """Locate a PostgreSQL CLI binary (pg_dump, pg_restore, psql) on PATH or Program Files."""
    found = shutil.which(tool_name)
    if found:
        return found

    exe_name = f"{tool_name}.exe" if os.name == "nt" and not tool_name.endswith(".exe") else tool_name
    search_patterns = [
        rf"C:\Program Files\PostgreSQL\*\bin\{exe_name}",
        rf"C:\Program Files (x86)\PostgreSQL\*\bin\{exe_name}",
    ]
    candidates = []
    for pattern in search_patterns:
        candidates.extend(glob.glob(pattern))
    if candidates:
        # Prefer highest installed PostgreSQL version
        candidates.sort(reverse=True)
        return candidates[0]

    raise FileNotFoundError(
        f"Could not find '{tool_name}'. Add PostgreSQL's bin directory to PATH or install PostgreSQL client tools."
    )


def persist_file_to_uploaded_assets(
    db: Session,
    filepath: str,
    filename: Optional[str] = None,
) -> bool:
    """Insert a disk file into uploaded_assets if not already present. Returns True if inserted."""
    if not os.path.isfile(filepath) or os.path.getsize(filepath) == 0:
        return False

    target_name = filename or os.path.basename(filepath)
    existing = db.query(UploadedAsset).filter(UploadedAsset.filename == target_name).first()
    if existing:
        return False

    mime_type, _ = mimetypes.guess_type(filepath)
    with open(filepath, "rb") as f:
        file_bytes = f.read()

    db.add(
        UploadedAsset(
            filename=target_name,
            content_type=mime_type or "application/octet-stream",
            file_data=file_bytes,
        )
    )
    return True


def backfill_dir_to_uploaded_assets(db: Session, upload_dir: str) -> tuple[int, int]:
    """
    Scan upload_dir and insert any missing files into uploaded_assets.
    Returns (inserted_count, skipped_count).
    """
    if not os.path.isdir(upload_dir):
        return (0, 0)

    inserted = 0
    skipped = 0
    for entry in sorted(os.listdir(upload_dir)):
        filepath = os.path.join(upload_dir, entry)
        if not os.path.isfile(filepath):
            continue
        if persist_file_to_uploaded_assets(db, filepath, filename=entry):
            inserted += 1
        else:
            skipped += 1

    if inserted > 0:
        db.commit()
    return (inserted, skipped)


def extract_uploaded_assets_to_dir(db: Session, upload_dir: str, overwrite: bool = False) -> tuple[int, int]:
    """
    Write binary blobs from uploaded_assets table to upload_dir on disk.
    Returns (written_count, skipped_count).
    """
    os.makedirs(upload_dir, exist_ok=True)
    written = 0
    skipped = 0

    for asset in db.query(UploadedAsset).all():
        dest = os.path.join(upload_dir, asset.filename)
        if not overwrite and os.path.exists(dest) and os.path.getsize(dest) > 0:
            skipped += 1
            continue
        with open(dest, "wb") as f:
            f.write(asset.file_data)
        written += 1

    return (written, skipped)
