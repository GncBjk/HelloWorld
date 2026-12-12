"""Komut satırı arayüzü.

    firsat --db firsat.db import-csv data/ornek_x1_ilanlar.csv
    firsat --db firsat.db import-new-prices data/ornek_sifir_fiyatlar.csv
    firsat --db firsat.db build-reference --as-of 2026-12-12
    firsat --db firsat.db value --brand BMW --model X1 --trim "xDrive25e M Sport" \
        --year 2025 --km 25000 --features "panoramik cam tavan"
    firsat --db firsat.db scan
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime

from . import db
from .collectors import CsvCollector
from .models import Listing, model_key
from .notify import default_notifier
from .valuation import build_references, load_reference, tl, valuate


def _as_of(value: str | None) -> date:
    return date.fromisoformat(value) if value else date.today()


def cmd_import_csv(args) -> None:
    conn = db.connect(args.db)
    collector = CsvCollector(args.path, source=args.source)
    seen_at = _as_of(args.as_of)
    n = 0
    for listing in collector.collect():
        db.upsert_listing(conn, listing, seen_at)
        n += 1
    conn.commit()
    print(f"{n} ilan içe aktarıldı.")


def cmd_import_new_prices(args) -> None:
    """CSV sütunları: brand, model, trim, month (YYYY-MM), price"""
    conn = db.connect(args.db)
    n = 0
    with open(args.path, encoding="utf-8") as fh:
        for r in csv.DictReader(line for line in fh if not line.lstrip().startswith("#")):
            db.set_new_car_price(conn, model_key(r["brand"], r["model"], r["trim"]),
                                 r["month"], float(r["price"]))
            n += 1
    conn.commit()
    print(f"{n} sıfır fiyat kaydı içe aktarıldı.")


def cmd_build_reference(args) -> None:
    conn = db.connect(args.db)
    refs = build_references(conn, _as_of(args.as_of))
    for r in refs:
        print(f"{r.model_key} {r.year}: medyan {tl(r.median_price)} TL, n={r.n}, "
              f"β={r.km_beta:.4f} ({r.beta_source}), σ={r.sigma:.3f}")
    print(f"{len(refs)} referans grubu hesaplandı.")


def cmd_value(args) -> None:
    conn = db.connect(args.db)
    listing = Listing(
        brand=args.brand, model=args.model, trim=args.trim, year=args.year, km=args.km,
        price=args.price, painted_parts=args.painted, replaced_parts=args.replaced,
        tramer_tl=args.tramer, heavy_damage=args.heavy_damage,
        features=[f.strip() for f in args.features.split(";") if f.strip()],
    )
    ref = load_reference(conn, listing.key, listing.year)
    if ref is None:
        raise SystemExit(f"Referans yok: {listing.key} {listing.year}. "
                         "Önce ilan içe aktarıp build-reference çalıştırın.")
    print(valuate(listing, ref).summary())


def cmd_scan(args) -> None:
    """Aktif ilanları değerler; fırsat ve şüpheli ilanları (aynı fiyat için bir kez) bildirir."""
    conn = db.connect(args.db)
    notifier = default_notifier()
    sent = 0
    for row in conn.execute("SELECT * FROM listings WHERE status = 'active'").fetchall():
        ref = load_reference(conn, row["model_key"], row["year"])
        if ref is None:
            continue
        listing = db.row_to_listing(row)
        v = valuate(listing, ref)
        if v.label not in ("firsat", "supheli"):
            continue
        already = conn.execute(
            "SELECT 1 FROM notifications WHERE listing_id = ? AND price = ?",
            (row["id"], row["price"]),
        ).fetchone()
        if already:
            continue
        head = "🟢 FIRSAT" if v.label == "firsat" else "⚠️ ŞÜPHELİ (çok ucuz, dikkat)"
        text = (
            f"{head}\n{listing.brand} {listing.model} {listing.trim} {listing.year}, "
            f"{tl(listing.km)} km\nİlan: {tl(listing.price)} TL — piyasanın "
            f"%{(1 - v.ratio) * 100:.0f} altında\n{v.summary()}\n{listing.url}"
        )
        notifier.send(text)
        conn.execute(
            "INSERT INTO notifications VALUES (?, ?, ?, ?)",
            (row["id"], row["price"], v.label, datetime.now().isoformat(timespec="seconds")),
        )
        sent += 1
    conn.commit()
    print(f"{sent} bildirim gönderildi.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="firsat", description="İkinci el araç fırsat botu")
    p.add_argument("--db", default="firsat.db", help="SQLite dosyası (varsayılan: firsat.db)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("import-csv", help="CSV'den ilan içe aktar")
    s.add_argument("path")
    s.add_argument("--source", default="csv")
    s.add_argument("--as-of", help="Görülme tarihi (YYYY-MM-DD), varsayılan bugün")
    s.set_defaults(func=cmd_import_csv)

    s = sub.add_parser("import-new-prices", help="Sıfır araç fiyat listesini içe aktar")
    s.add_argument("path")
    s.set_defaults(func=cmd_import_new_prices)

    s = sub.add_parser("build-reference", help="Referans tablosunu yeniden hesapla")
    s.add_argument("--as-of")
    s.set_defaults(func=cmd_build_reference)

    s = sub.add_parser("value", help="Tek bir aracı değerle")
    s.add_argument("--brand", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--trim", required=True)
    s.add_argument("--year", type=int, required=True)
    s.add_argument("--km", type=int, required=True)
    s.add_argument("--price", type=float, help="Varsa ilan fiyatı (fırsat skoru için)")
    s.add_argument("--painted", type=int, default=0, help="Boyalı parça sayısı")
    s.add_argument("--replaced", type=int, default=0, help="Değişen parça sayısı")
    s.add_argument("--tramer", type=float, default=0.0, help="Tramer tutarı (TL)")
    s.add_argument("--heavy-damage", action="store_true", help="Ağır hasar kayıtlı")
    s.add_argument("--features", default="", help="';' ile ayrılmış donanımlar")
    s.set_defaults(func=cmd_value)

    s = sub.add_parser("scan", help="Aktif ilanları tara ve fırsatları bildir")
    s.set_defaults(func=cmd_scan)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
