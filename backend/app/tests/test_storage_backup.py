import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from decimal import Decimal
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.models import (
    Banner,
    Category,
    Inventory,
    Product,
    ProductImage,
    ProductVariant,
    UploadedAsset,
)
from app.utils.storage_backup import (
    backfill_dir_to_uploaded_assets,
    ensure_sslmode_for_remote,
    extract_uploaded_assets_to_dir,
    find_pg_tool,
    normalize_postgres_url,
    persist_file_to_uploaded_assets,
)
from catalog_snapshot import export_catalog, restore_catalog


def _make_memory_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        bind=engine,
        tables=[
            UploadedAsset.__table__,
            Category.__table__,
            Product.__table__,
            ProductVariant.__table__,
            Inventory.__table__,
            ProductImage.__table__,
            Banner.__table__,
        ],
    )
    Session = sessionmaker(bind=engine)
    return Session()


def test_postgres_url_helpers():
    assert normalize_postgres_url("postgres://u:p@host/db") == "postgresql://u:p@host/db"
    assert normalize_postgres_url("postgresql://u:p@localhost/db") == "postgresql://u:p@localhost/db"
    assert ensure_sslmode_for_remote("postgresql://u:p@localhost:5432/db") == "postgresql://u:p@localhost:5432/db"
    assert ensure_sslmode_for_remote("postgres://u:p@dpg-123.oregon-postgres.render.com/db") == (
        "postgresql://u:p@dpg-123.oregon-postgres.render.com/db?sslmode=require"
    )
    assert ensure_sslmode_for_remote("postgresql://u:p@host/db?sslmode=verify-full") == (
        "postgresql://u:p@host/db?sslmode=verify-full"
    )


def test_find_pg_tools():
    assert os.path.isfile(find_pg_tool("pg_dump"))
    assert os.path.isfile(find_pg_tool("pg_restore"))


def test_backfill_and_extract_roundtrip(tmp_path):
    db = _make_memory_session()
    try:
        src_dir = tmp_path / "uploads_src"
        src_dir.mkdir()
        (src_dir / "photo1.jpg").write_bytes(b"fake-jpg-bytes")
        (src_dir / "photo2.png").write_bytes(b"fake-png-bytes")
        (src_dir / "empty.jpg").write_bytes(b"")

        inserted, skipped = backfill_dir_to_uploaded_assets(db, str(src_dir))
        assert inserted == 2
        assert skipped == 1  # empty.jpg skipped

        # Re-running should be idempotent
        inserted_again, skipped_again = backfill_dir_to_uploaded_assets(db, str(src_dir))
        assert inserted_again == 0
        assert skipped_again == 3

        assert persist_file_to_uploaded_assets(db, str(src_dir / "photo1.jpg")) is False

        out_dir = tmp_path / "uploads_out"
        written, out_skipped = extract_uploaded_assets_to_dir(db, str(out_dir))
        assert written == 2
        assert out_skipped == 0
        assert (out_dir / "photo1.jpg").read_bytes() == b"fake-jpg-bytes"
        assert (out_dir / "photo2.png").read_bytes() == b"fake-png-bytes"
    finally:
        db.close()


def test_catalog_snapshot_export_and_restore(tmp_path):
    src_db = _make_memory_session()
    dst_db = _make_memory_session()
    try:
        src_uploads = tmp_path / "src_uploads"
        src_uploads.mkdir()
        (src_uploads / "cat.png").write_bytes(b"cat-img")
        (src_uploads / "prod.jpg").write_bytes(b"prod-img")

        cat = Category(id="cat-1", name="BAGS", slug="bags", image_url="/uploads/cat.png")
        prod = Product(
            id="prod-1",
            name="Test Bag",
            slug="test-bag",
            sku="BAG-1",
            selling_price=Decimal("249.00"),
            category_id="cat-1",
            status="published",
        )
        var = ProductVariant(
            id="var-1",
            product_id="prod-1",
            sku="BAG-1-M",
            attributes={"size": "M"},
            selling_price=Decimal("249.00"),
        )
        inv = Inventory(id="inv-1", variant_id="var-1", current_stock=5, reserved_stock=0, low_stock_threshold=2)
        img = ProductImage(id="img-1", product_id="prod-1", image_url="/uploads/prod.jpg", is_main=True)
        ban = Banner(id="ban-1", title="Hero", image_url="/uploads/cat.png", display_order=1, is_active=True)
        src_db.add_all([cat, prod, var, inv, img, ban])
        src_db.commit()

        data_dir = tmp_path / "data"
        export_summary = export_catalog(src_db, str(src_uploads), data_dir=str(data_dir))
        assert export_summary["products"] == 1
        assert export_summary["copied_files"] == 2

        dst_uploads = tmp_path / "dst_uploads"
        restore_summary = restore_catalog(dst_db, str(dst_uploads), data_dir=str(data_dir))
        assert restore_summary["restored_files"] == 2
        assert dst_db.query(Product).count() == 1
        assert dst_db.query(Category).count() == 1
        assert dst_db.query(ProductVariant).count() == 1
        assert dst_db.query(Inventory).count() == 1
        assert dst_db.query(ProductImage).count() == 1
        assert dst_db.query(Banner).count() == 1
        assert dst_db.query(UploadedAsset).count() == 2
        assert (dst_uploads / "prod.jpg").read_bytes() == b"prod-img"
    finally:
        src_db.close()
        dst_db.close()
