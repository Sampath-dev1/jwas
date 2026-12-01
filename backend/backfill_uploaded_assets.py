"""Backfill local backend/uploads files into the PostgreSQL uploaded_assets table."""

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
import app.models.models  # noqa: F401 - ensures models are registered on Base
from app.utils.storage_backup import backfill_dir_to_uploaded_assets


def main() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        inserted, skipped = backfill_dir_to_uploaded_assets(db, settings.UPLOAD_DIR)
        print(f"Backfill complete: inserted={inserted}, already_present={skipped}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
