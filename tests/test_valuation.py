from datetime import date
from pathlib import Path

import pytest

from firsat import db
from firsat.collectors import CsvCollector
from firsat.models import Listing, model_key
from firsat.valuation import (
    build_references,
    damage_factor,
    feature_factor,
    load_reference,
    theil_sen_slope,
    valuate,
    weighted_median,
)

DATA = Path(__file__).resolve().parent.parent / "data"
AS_OF = date(2026, 12, 12)
X1 = dict(brand="BMW", model="X1", trim="xDrive25e M Sport", year=2025)


def _car(**kw) -> Listing:
    return Listing(**{**X1, "km": 25_000, **kw})


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    for listing in CsvCollector(DATA / "ornek_x1_ilanlar.csv").collect():
        db.upsert_listing(c, listing, AS_OF)
    import csv
    with open(DATA / "ornek_sifir_fiyatlar.csv", encoding="utf-8") as fh:
        for r in csv.DictReader(l for l in fh if not l.startswith("#")):
            db.set_new_car_price(c, model_key(r["brand"], r["model"], r["trim"]),
                                 r["month"], float(r["price"]))
    c.commit()
    build_references(c, AS_OF)
    return c


def test_weighted_median():
    assert weighted_median([1, 2, 3]) == 2
    assert weighted_median([1, 2, 3, 4]) == 2.5
    assert weighted_median([1, 10], [3, 1]) == 1


def test_theil_sen_ignores_outlier():
    xs = [0, 1, 2, 3, 4, 5]
    ys = [10, 8, 6, 4, 2, 100]   # eğim -2, son nokta aykırı
    assert theil_sen_slope(xs, ys) == pytest.approx(-2)


def test_damage_and_feature_factors():
    assert damage_factor(_car()) == 1.0
    assert damage_factor(_car(painted_parts=2, replaced_parts=1)) == pytest.approx(0.99 ** 2 * 0.97)
    assert damage_factor(_car(heavy_damage=True)) == pytest.approx(0.70)
    # "panoramik" ve "sunroof" aynı donanım; prim bir kez uygulanır
    assert feature_factor(_car(features=["Panoramik cam tavan", "sunroof"])) == pytest.approx(1.005)


def test_reference_excludes_outlier(conn):
    ref = load_reference(conn, model_key("BMW", "X1", "xDrive25e M Sport"), 2025)
    assert ref is not None
    assert ref.n == 11                      # 12 ilan, 2.250.000 TL'lik ilan dışlandı
    assert 4_250_000 < ref.median_price < 4_450_000


def test_valuate_user_car(conn):
    ref = load_reference(conn, model_key("BMW", "X1", "xDrive25e M Sport"), 2025)
    v = valuate(_car(features=["panoramik cam tavan"]), ref)
    assert 4_150_000 < v.estimate < 4_450_000
    assert v.dealer_buy < v.realistic_sale < v.estimate
    assert v.label == "degerleme"


def test_labels(conn):
    ref = load_reference(conn, model_key("BMW", "X1", "xDrive25e M Sport"), 2025)
    assert valuate(_car(price=2_250_000), ref).label == "supheli"
    assert valuate(_car(price=4_000_000), ref).label == "firsat"
    assert valuate(_car(price=4_300_000), ref).label == "normal"
    assert valuate(_car(price=4_800_000), ref).label == "pahali"


def test_damage_lowers_estimate(conn):
    ref = load_reference(conn, model_key("BMW", "X1", "xDrive25e M Sport"), 2025)
    clean = valuate(_car(), ref).estimate
    damaged = valuate(_car(painted_parts=2, replaced_parts=1, tramer_tl=150_000), ref).estimate
    assert damaged < clean * 0.95
