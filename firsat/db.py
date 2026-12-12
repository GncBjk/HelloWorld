"""SQLite veritabanı: ilan arşivi, fiyat geçmişi, sıfır fiyatlar ve referans tablosu.

Siteden gelen veri burada birikir; değerleme her zaman bu veritabanından yapılır.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

from .models import Listing

SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id              INTEGER PRIMARY KEY,
    source          TEXT NOT NULL,
    source_id       TEXT NOT NULL,
    model_key       TEXT NOT NULL,
    brand           TEXT NOT NULL,
    model           TEXT NOT NULL,
    trim            TEXT NOT NULL,
    year            INTEGER NOT NULL,
    km              INTEGER NOT NULL,
    price           REAL NOT NULL,
    fuel            TEXT, transmission TEXT, color TEXT, seller_type TEXT, city TEXT,
    painted_parts   INTEGER NOT NULL DEFAULT 0,
    replaced_parts  INTEGER NOT NULL DEFAULT 0,
    tramer_tl       REAL NOT NULL DEFAULT 0,
    heavy_damage    INTEGER NOT NULL DEFAULT 0,
    features        TEXT NOT NULL DEFAULT '[]',
    listed_at       TEXT,
    url             TEXT, title TEXT,
    first_seen      TEXT NOT NULL,
    last_seen       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active',   -- active / removed
    removed_at      TEXT,
    UNIQUE (source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_listings_group ON listings (model_key, year, status);

CREATE TABLE IF NOT EXISTS price_history (
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    seen_at     TEXT NOT NULL,
    price       REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS new_car_prices (
    model_key   TEXT NOT NULL,
    month       TEXT NOT NULL,      -- YYYY-MM
    price       REAL NOT NULL,
    PRIMARY KEY (model_key, month)
);

CREATE TABLE IF NOT EXISTS reference (
    model_key   TEXT NOT NULL,
    year        INTEGER NOT NULL,
    computed_at TEXT NOT NULL,
    ln_median   REAL NOT NULL,
    median_km   REAL NOT NULL,
    km_beta     REAL NOT NULL,
    beta_source TEXT NOT NULL,      -- group / pooled / default
    sigma       REAL NOT NULL,
    n           INTEGER NOT NULL,
    new_price   REAL,
    PRIMARY KEY (model_key, year)
);

CREATE TABLE IF NOT EXISTS notifications (
    listing_id  INTEGER NOT NULL REFERENCES listings(id),
    price       REAL NOT NULL,
    label       TEXT NOT NULL,
    sent_at     TEXT NOT NULL,
    PRIMARY KEY (listing_id, price)
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _iso(d: date | datetime | None) -> str | None:
    return d.isoformat() if d else None


def upsert_listing(conn: sqlite3.Connection, listing: Listing, seen_at: date) -> int:
    """İlanı ekler ya da günceller. Fiyat değiştiyse geçmişe yazar. İlan id'sini döner."""
    if listing.price is None:
        raise ValueError("Veritabanına fiyatı olmayan ilan eklenemez")
    if not listing.source_id:
        raise ValueError("İlanın source_id değeri boş olamaz")

    seen = seen_at.isoformat()
    row = conn.execute(
        "SELECT id, price FROM listings WHERE source = ? AND source_id = ?",
        (listing.source, listing.source_id),
    ).fetchone()

    fields = dict(
        model_key=listing.key, brand=listing.brand, model=listing.model, trim=listing.trim,
        year=listing.year, km=listing.km, price=listing.price, fuel=listing.fuel,
        transmission=listing.transmission, color=listing.color,
        seller_type=listing.seller_type, city=listing.city,
        painted_parts=listing.painted_parts, replaced_parts=listing.replaced_parts,
        tramer_tl=listing.tramer_tl, heavy_damage=int(listing.heavy_damage),
        features=json.dumps(listing.features, ensure_ascii=False),
        listed_at=_iso(listing.listed_at), url=listing.url, title=listing.title,
    )

    if row is None:
        cols = ["source", "source_id", *fields, "first_seen", "last_seen", "status"]
        vals = [listing.source, listing.source_id, *fields.values(), seen, seen, "active"]
        cur = conn.execute(
            f"INSERT INTO listings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            vals,
        )
        listing_id = cur.lastrowid
        conn.execute(
            "INSERT INTO price_history (listing_id, seen_at, price) VALUES (?, ?, ?)",
            (listing_id, seen, listing.price),
        )
    else:
        listing_id = row["id"]
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE listings SET {sets}, last_seen = ?, status = 'active', removed_at = NULL "
            "WHERE id = ?",
            [*fields.values(), seen, listing_id],
        )
        if row["price"] != listing.price:
            conn.execute(
                "INSERT INTO price_history (listing_id, seen_at, price) VALUES (?, ?, ?)",
                (listing_id, seen, listing.price),
            )
    return listing_id


def mark_removed(conn: sqlite3.Connection, source: str, model_key: str,
                 seen_ids: set[str], seen_at: date) -> int:
    """Bir modelin TAM taramasından sonra, görülmeyen aktif ilanları 'kalktı' işaretler.

    Yalnızca o model için tüm ilanların tarandığı durumda çağrılmalıdır; günlük
    "sadece yeni ilanlar" taramasından sonra çağrılırsa hâlâ yayındaki ilanlar
    yanlışlıkla kalkmış sayılır.
    """
    rows = conn.execute(
        "SELECT id, source_id FROM listings WHERE source = ? AND model_key = ? AND status = 'active'",
        (source, model_key),
    ).fetchall()
    gone = [r["id"] for r in rows if r["source_id"] not in seen_ids]
    conn.executemany(
        "UPDATE listings SET status = 'removed', removed_at = ? WHERE id = ?",
        [(seen_at.isoformat(), i) for i in gone],
    )
    return len(gone)


def set_new_car_price(conn: sqlite3.Connection, key: str, month: str, price: float) -> None:
    conn.execute(
        "INSERT INTO new_car_prices (model_key, month, price) VALUES (?, ?, ?) "
        "ON CONFLICT (model_key, month) DO UPDATE SET price = excluded.price",
        (key, month, price),
    )


def new_car_price(conn: sqlite3.Connection, key: str, month: str) -> float | None:
    """Verilen aydaki (yoksa ondan önceki en yakın aydaki) sıfır fiyatı."""
    row = conn.execute(
        "SELECT price FROM new_car_prices WHERE model_key = ? AND month <= ? "
        "ORDER BY month DESC LIMIT 1",
        (key, month),
    ).fetchone()
    if row is None:  # Listede daha eski ay yoksa en eski kaydı kullan
        row = conn.execute(
            "SELECT price FROM new_car_prices WHERE model_key = ? ORDER BY month ASC LIMIT 1",
            (key,),
        ).fetchone()
    return row["price"] if row else None


def row_to_listing(row: sqlite3.Row) -> Listing:
    return Listing(
        brand=row["brand"], model=row["model"], trim=row["trim"], year=row["year"],
        km=row["km"], price=row["price"], source=row["source"], source_id=row["source_id"],
        fuel=row["fuel"] or "", transmission=row["transmission"] or "",
        color=row["color"] or "", seller_type=row["seller_type"] or "",
        city=row["city"] or "", painted_parts=row["painted_parts"],
        replaced_parts=row["replaced_parts"], tramer_tl=row["tramer_tl"],
        heavy_damage=bool(row["heavy_damage"]), features=json.loads(row["features"]),
        listed_at=date.fromisoformat(row["listed_at"]) if row["listed_at"] else None,
        url=row["url"] or "", title=row["title"] or "",
    )
