"""Export and restore non-PII JWAS catalog data (categories, products, variants, inventory, images, banners)."""

import argparse
import json
import os
import shutil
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
        }
        for p in db.query(Product).order_by(Product.created_at, Product.id).all()
    ]

    variants = [
        {
            "id": v.id,
            "product_id": v.product_id,
            "sku": v.sku,
            "attributes": v.attributes or {},
            "selling_price": str(v.selling_price),
            "original_price": str(v.original_price) if v.original_price is not None else None,
            "is_active": v.is_active,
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

    snapshot_path = os.path.join(data_dir, "catalog_snapshot.json")
    with open(snapshot_path, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2, ensure_ascii=False)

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

    # Restore parent categories before child categories
    cats = snapshot.get("categories", [])
    ordered_cats = sorted(cats, key=lambda c: 0 if not c.get("parent_id") else 1)
    for c in ordered_cats:
        if not db.query(Category).filter(Category.id == c["id"]).first():
            db.add(Category(**c))
    db.flush()

    for p in snapshot.get("products", []):
        if not db.query(Product).filter(Product.id == p["id"]).first():
            prod_data = dict(p)
            prod_data["selling_price"] = Decimal(prod_data["selling_price"])
            if prod_data.get("original_price") is not None:
                prod_data["original_price"] = Decimal(prod_data["original_price"])
            db.add(Product(**prod_data))
    db.flush()

    for v in snapshot.get("product_variants", []):
        if not db.query(ProductVariant).filter(ProductVariant.id == v["id"]).first():
            var_data = dict(v)
            var_data["selling_price"] = Decimal(var_data["selling_price"])
            if var_data.get("original_price") is not None:
                var_data["original_price"] = Decimal(var_data["original_price"])
            db.add(ProductVariant(**var_data))
    db.flush()

    for inv in snapshot.get("inventory", []):
        if not db.query(Inventory).filter(Inventory.variant_id == inv["variant_id"]).first():
            db.add(Inventory(**inv))

    for img in snapshot.get("product_images", []):
        if not db.query(ProductImage).filter(ProductImage.id == img["id"]).first():
            db.add(ProductImage(**img))

    for b in snapshot.get("banners", []):
        if not db.query(Banner).filter(Banner.id == b["id"]).first():
            db.add(Banner(**b))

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
