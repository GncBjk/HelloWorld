from datetime import date

from firsat import db
from firsat.models import Listing


def _listing(price: float, source_id: str = "1") -> Listing:
    return Listing(brand="BMW", model="X1", trim="xDrive25e M Sport", year=2025,
                   km=20_000, price=price, source="test", source_id=source_id)


def test_upsert_tracks_price_history(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    lid = db.upsert_listing(conn, _listing(4_400_000), date(2026, 12, 1))
    assert db.upsert_listing(conn, _listing(4_400_000), date(2026, 12, 2)) == lid
    db.upsert_listing(conn, _listing(4_250_000), date(2026, 12, 5))

    prices = [r["price"] for r in conn.execute(
        "SELECT price FROM price_history WHERE listing_id = ? ORDER BY seen_at", (lid,))]
    assert prices == [4_400_000, 4_250_000]       # aynı fiyat tekrar yazılmaz
    row = conn.execute("SELECT * FROM listings WHERE id = ?", (lid,)).fetchone()
    assert row["price"] == 4_250_000
    assert row["first_seen"] == "2026-12-01" and row["last_seen"] == "2026-12-05"


def test_mark_removed(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    for sid in ("1", "2", "3"):
        db.upsert_listing(conn, _listing(4_300_000, sid), date(2026, 12, 1))
    key = _listing(0).key
    assert db.mark_removed(conn, "test", key, {"1", "3"}, date(2026, 12, 2)) == 1
    status = dict(conn.execute("SELECT source_id, status FROM listings").fetchall())
    assert status == {"1": "active", "2": "removed", "3": "active"}


def test_new_car_price_forward_fill(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    db.set_new_car_price(conn, "k", "2026-03", 100)
    db.set_new_car_price(conn, "k", "2026-07", 110)
    assert db.new_car_price(conn, "k", "2026-05") == 100
    assert db.new_car_price(conn, "k", "2026-12") == 110
    assert db.new_car_price(conn, "k", "2025-01") == 100   # öncesi yoksa en eski
    assert db.new_car_price(conn, "yok", "2026-05") is None
