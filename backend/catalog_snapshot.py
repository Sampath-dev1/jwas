"""Export and restore non-PII JWAS catalog data (categories, products, variants, inventory, images, banners)."""

import argparse
import json
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.models.models import (
    Banner,
    Category,
    Inventory,
    Product,
    ProductImage,
    ProductVariant,
)
from app.utils.storage_backup import persist_file_to_uploaded_assets


DEFAULT_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_SNAPSHOT_LOCK = threading.Lock()


def _dt_to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.isoformat()


def _iso_to_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _upsert_model(db: Session, model_cls, lookup_col, lookup_val, data: dict) -> None:
    """Insert a row or update all of its columns to match `data`."""
    existing = db.query(model_cls).filter(lookup_col == lookup_val).first()
    if existing:
        for key, val in data.items():
            setattr(existing, key, val)
    else:
        db.add(model_cls(**data))


def export_catalog(db: Session, upload_dir: str, data_dir: str = DEFAULT_DATA_DIR) -> dict:
    """Export categories, products, variants, inventory, images, banners, and referenced upload files."""
    uploads_out = os.path.join(data_dir, "uploads")
    os.makedirs(uploads_out, exist_ok=True)

    categories = [
        {
            "id": c.id,
            "name": c.name,
            "slug": c.slug,
            "description": c.description,
            "image_url": c.image_url,
            "parent_id": c.parent_id,
            "is_published": c.is_published,
            "is_nav_visible": c.is_nav_visible,
            "is_home_visible": c.is_home_visible,
            "display_order": c.display_order,
            "seo_title": c.seo_title,
            "seo_description": c.seo_description,
            "created_at": _dt_to_iso(c.created_at),
            "updated_at": _dt_to_iso(c.updated_at),
        }
        for c in db.query(Category).order_by(Category.display_order, Category.name).all()
    ]

    products = [
        {
            "id": p.id,
            "name": p.name,
            "slug": p.slug,
            "sku": p.sku,
            "description": p.description,
            "specifications": p.specifications or {},
            "selling_price": str(p.selling_price),
            "original_price": str(p.original_price) if p.original_price is not None else None,
            "status": p.status,
            "is_featured": p.is_featured,
            "is_new_arrival": p.is_new_arrival,
            "is_best_seller": p.is_best_seller,
            "category_id": p.category_id,
            "subcategory_id": p.subcategory_id,
            "seo_title": p.seo_title,
            "seo_description": p.seo_description,
            "created_at": _dt_to_iso(p.created_at),
            "updated_at": _dt_to_iso(p.updated_at),
        }
        for p in db.query(Product).order_by(Product.created_at, Product.id).all()
    ]

    variants = [
        {
            "id": v.id,
            "product_id": v.product_id,
            "sku": v.sku,
            "attributes": v.attributes or {},
            "selling_price": str(v.selling_price) if v.selling_price is not None else None,
            "original_price": str(v.original_price) if v.original_price is not None else None,
            "is_active": v.is_active,
            "created_at": _dt_to_iso(v.created_at),
        }
        for v in db.query(ProductVariant).order_by(ProductVariant.product_id, ProductVariant.id).all()
    ]

    inventories = [
        {
            "id": inv.id,
            "variant_id": inv.variant_id,
            "current_stock": inv.current_stock,
            "reserved_stock": inv.reserved_stock,
            "low_stock_threshold": inv.low_stock_threshold,
            "updated_at": _dt_to_iso(inv.updated_at),
        }
        for inv in db.query(Inventory).order_by(Inventory.variant_id).all()
    ]

    product_images = [
        {
            "id": img.id,
            "product_id": img.product_id,
            "variant_id": img.variant_id,
            "image_url": img.image_url,
            "alt_text": img.alt_text,
            "display_order": img.display_order,
            "is_main": img.is_main,
            "created_at": _dt_to_iso(img.created_at),
        }
        for img in db.query(ProductImage).order_by(ProductImage.product_id, ProductImage.display_order).all()
    ]

    banners = [
        {
            "id": b.id,
            "title": b.title,
            "image_url": b.image_url,
            "destination_url": b.destination_url,
            "button_text": b.button_text,
            "display_order": b.display_order,
            "is_active": b.is_active,
            "created_at": _dt_to_iso(b.created_at),
        }
        for b in db.query(Banner).order_by(Banner.display_order).all()
    ]

    copied_files = 0
    if os.path.isdir(upload_dir):
        for fname in sorted(os.listdir(upload_dir)):
            src = os.path.join(upload_dir, fname)
            if os.path.isfile(src) and os.path.getsize(src) > 0:
                shutil.copy2(src, os.path.join(uploads_out, fname))
                copied_files += 1

    snapshot = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "categories": categories,
        "products": products,
        "product_variants": variants,
        "inventory": inventories,
        "product_images": product_images,
        "banners": banners,
    }

    os.makedirs(data_dir, exist_ok=True)
    snapshot_path = os.path.join(data_dir, "catalog_snapshot.json")
    with _SNAPSHOT_LOCK:
        fd, tmp_path = tempfile.mkstemp(prefix="catalog_snapshot_", suffix=".tmp", dir=data_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, snapshot_path)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

    return {
        "snapshot_path": snapshot_path,
        "categories": len(categories),
        "products": len(products),
        "variants": len(variants),
        "inventory": len(inventories),
        "product_images": len(product_images),
        "banners": len(banners),
        "copied_files": copied_files,
    }


def restore_catalog(db: Session, upload_dir: str, data_dir: str = DEFAULT_DATA_DIR) -> dict:
    """Idempotently restore catalog_snapshot.json and data/uploads into db and upload_dir."""
    snapshot_path = os.path.join(data_dir, "catalog_snapshot.json")
    uploads_src = os.path.join(data_dir, "uploads")
    if not os.path.isfile(snapshot_path):
        raise FileNotFoundError(f"Snapshot file not found: {snapshot_path}")

    with open(snapshot_path, "r", encoding="utf-8") as f:
        snapshot = json.load(f)

    os.makedirs(upload_dir, exist_ok=True)
    restored_files = 0
    if os.path.isdir(uploads_src):
        for fname in sorted(os.listdir(uploads_src)):
            src = os.path.join(uploads_src, fname)
            if os.path.isfile(src):
                dest = os.path.join(upload_dir, fname)
                if not (os.path.exists(dest) and os.path.getsize(dest) > 0):
                    shutil.copy2(src, dest)
                    restored_files += 1
                persist_file_to_uploaded_assets(db, dest, filename=fname)

    # Restore parent categories before child categories (upsert every field)
    cats = snapshot.get("categories", [])
    ordered_cats = sorted(cats, key=lambda c: 0 if not c.get("parent_id") else 1)
    for c in ordered_cats:
        cat_data = dict(c)
        for dt_field in ("created_at", "updated_at"):
            if dt_field in cat_data:
                cat_data[dt_field] = _iso_to_dt(cat_data[dt_field])
        _upsert_model(db, Category, Category.id, cat_data["id"], cat_data)
    db.flush()

    for p in snapshot.get("products", []):
        prod_data = dict(p)
        prod_data["selling_price"] = Decimal(prod_data["selling_price"])
        if prod_data.get("original_price") is not None:
            prod_data["original_price"] = Decimal(prod_data["original_price"])
        for dt_field in ("created_at", "updated_at"):
            if dt_field in prod_data:
                prod_data[dt_field] = _iso_to_dt(prod_data[dt_field])
        _upsert_model(db, Product, Product.id, prod_data["id"], prod_data)
    db.flush()

    for v in snapshot.get("product_variants", []):
        var_data = dict(v)
        if var_data.get("selling_price") is not None:
            var_data["selling_price"] = Decimal(var_data["selling_price"])
        if var_data.get("original_price") is not None:
            var_data["original_price"] = Decimal(var_data["original_price"])
        if "created_at" in var_data:
            var_data["created_at"] = _iso_to_dt(var_data["created_at"])
        _upsert_model(db, ProductVariant, ProductVariant.id, var_data["id"], var_data)
    db.flush()

    for inv in snapshot.get("inventory", []):
        inv_data = dict(inv)
        if "updated_at" in inv_data:
            inv_data["updated_at"] = _iso_to_dt(inv_data["updated_at"])
        _upsert_model(db, Inventory, Inventory.variant_id, inv_data["variant_id"], inv_data)

    # Sync product images 1-to-1 for every product in the snapshot
    snapshot_images = snapshot.get("product_images", [])
    snapshot_image_ids_by_product: dict[str, set[str]] = {}
    for img in snapshot_images:
        snapshot_image_ids_by_product.setdefault(img["product_id"], set()).add(img["id"])
    for prod_id, keep_ids in snapshot_image_ids_by_product.items():
        db.query(ProductImage).filter(
            ProductImage.product_id == prod_id,
            ~ProductImage.id.in_(keep_ids),
        ).delete(synchronize_session=False)
    for img in snapshot_images:
        img_data = dict(img)
        if "created_at" in img_data:
            img_data["created_at"] = _iso_to_dt(img_data["created_at"])
        _upsert_model(db, ProductImage, ProductImage.id, img_data["id"], img_data)

    for b in snapshot.get("banners", []):
        ban_data = dict(b)
        if "created_at" in ban_data:
            ban_data["created_at"] = _iso_to_dt(ban_data["created_at"])
        _upsert_model(db, Banner, Banner.id, ban_data["id"], ban_data)

    db.commit()
    return {"restored_files": restored_files, "products": len(snapshot.get("products", []))}


def main() -> None:
    parser = argparse.ArgumentParser(description="Export or restore non-PII JWAS catalog snapshot.")
    parser.add_argument("action", choices=["export", "restore"])
    args = parser.parse_args()

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if args.action == "export":
            summary = export_catalog(db, settings.UPLOAD_DIR)
            print("Export complete:", summary)
        else:
            summary = restore_catalog(db, settings.UPLOAD_DIR)
            print("Restore complete:", summary)
    finally:
        db.close()


if __name__ == "__main__":
    main()
