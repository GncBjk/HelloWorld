"""Değerleme matematiği.

Model (hedonik, log ölçeğinde):

    ln(Fiyat) = θ[model, yıl] − β·(km − km_ref)/10.000 + ln(f_hasar) + ln(f_donanım) + hata

1. Her ilanın fiyatı, sıfır fiyat endeksiyle bugüne taşınır ve hasar/donanım
   etkisinden arındırılır ("temiz eşdeğer fiyat").
2. β (km katsayısı) gruptaki ilanlardan Theil–Sen ile öğrenilir; yetmezse aynı
   modelin tüm yılları birlikte kullanılır; o da yetmezse varsayılan değer.
3. θ = km'ye göre düzeltilmiş temiz fiyatların ağırlıklı medyanı (yeni ilan daha ağır).
4. σ = ağırlıklı MAD ile tahmin edilen tipik hata; z = (ln ilan − ln tahmin) / σ.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import date

from . import db
from .config import DEFAULT_CONFIG, Config
from .models import Listing

def tl(value: float) -> str:
    """Türkçe binlik ayırıcıyla tam sayı biçimi: 4350000 -> '4.350.000'."""
    return f"{value:,.0f}".replace(",", ".")


# --------------------------------------------------------------------------- #
# Yardımcı istatistik fonksiyonları
# --------------------------------------------------------------------------- #


def weighted_median(values: list[float], weights: list[float] | None = None) -> float:
    if not values:
        raise ValueError("Boş listenin medyanı alınamaz")
    if weights is None:
        weights = [1.0] * len(values)
    pairs = sorted(zip(values, weights))
    total = sum(w for _, w in pairs)
    acc = 0.0
    for i, (v, w) in enumerate(pairs):
        acc += w
        if acc >= total / 2:
            # Tam yarıya denk gelirse bir sonraki değerle ortala
            if math.isclose(acc, total / 2) and i + 1 < len(pairs):
                return (v + pairs[i + 1][0]) / 2
            return v
    return pairs[-1][0]


def theil_sen_slope(xs: list[float], ys: list[float], min_dx: float = 0.1) -> float | None:
    """Aykırı değerlere dayanıklı eğim: tüm nokta çiftlerinin eğimlerinin medyanı."""
    slopes = []
    for i in range(len(xs)):
        for j in range(i + 1, len(xs)):
            dx = xs[j] - xs[i]
            if abs(dx) >= min_dx:
                slopes.append((ys[j] - ys[i]) / dx)
    return weighted_median(slopes) if slopes else None


# --------------------------------------------------------------------------- #
# Hasar ve donanım çarpanları
# --------------------------------------------------------------------------- #


def damage_factor(listing: Listing, cfg: Config = DEFAULT_CONFIG,
                  value_hint: float | None = None) -> float:
    f = (1 - cfg.painted_part_discount) ** listing.painted_parts
    f *= (1 - cfg.replaced_part_discount) ** listing.replaced_parts
    base = value_hint or listing.price
    if listing.tramer_tl and base:
        ratio = min(listing.tramer_tl / base, cfg.tramer_ratio_cap)
        f *= 1 - cfg.tramer_ratio_coef * ratio
    if listing.heavy_damage:
        f *= cfg.heavy_damage_factor
    return f


def feature_factor(listing: Listing, cfg: Config = DEFAULT_CONFIG) -> float:
    text = " ".join(listing.features).casefold()
    f = 1.0
    seen_bonus = False
    for keyword, premium in cfg.feature_premiums.items():
        # "panoramik" ve "sunroof" aynı donanım için iki kez sayılmasın
        if keyword in text and not seen_bonus:
            f *= 1 + premium
            seen_bonus = True
    return f


# --------------------------------------------------------------------------- #
# Referans tablosu
# --------------------------------------------------------------------------- #


@dataclass
class Reference:
    model_key: str
    year: int
    computed_at: str
    ln_median: float
    median_km: float        # 10.000 km biriminde
    km_beta: float
    beta_source: str
    sigma: float
    n: int
    new_price: float | None

    @property
    def median_price(self) -> float:
        return math.exp(self.ln_median)


@dataclass
class _Point:
    listing_id: int
    x: float        # km / 10.000
    y: float        # ln(temiz eşdeğer fiyat, bugüne endekslenmiş)
    w: float        # zaman ağırlığı


def _price_date(conn: sqlite3.Connection, row: sqlite3.Row) -> date:
    """Mevcut fiyatın belirlendiği tarih."""
    changes = conn.execute(
        "SELECT seen_at FROM price_history WHERE listing_id = ? ORDER BY seen_at",
        (row["id"],),
    ).fetchall()
    if len(changes) > 1:
        return date.fromisoformat(changes[-1]["seen_at"])
    if row["listed_at"]:
        return date.fromisoformat(row["listed_at"])
    return date.fromisoformat(row["first_seen"])


def _index_factor(conn: sqlite3.Connection, key: str, when: date, as_of: date) -> float:
    then = db.new_car_price(conn, key, when.strftime("%Y-%m"))
    now = db.new_car_price(conn, key, as_of.strftime("%Y-%m"))
    return now / then if then and now else 1.0


def _points(conn: sqlite3.Connection, key: str, year: int | None, as_of: date,
            cfg: Config) -> dict[int, list[_Point]]:
    """Referansa girecek ilanları yıl bazında gruplanmış noktalar olarak döner."""
    sql = "SELECT * FROM listings WHERE model_key = ?"
    args: list = [key]
    if year is not None:
        sql += " AND year = ?"
        args.append(year)
    out: dict[int, list[_Point]] = {}
    for row in conn.execute(sql, args).fetchall():
        when = _price_date(conn, row)
        age = (as_of - when).days
        if age < 0 or age > cfg.window_days:
            continue
        listing = db.row_to_listing(row)
        price = row["price"] * _index_factor(conn, key, when, as_of)
        clean = price / damage_factor(listing, cfg) / feature_factor(listing, cfg)
        out.setdefault(row["year"], []).append(_Point(
            listing_id=row["id"],
            x=row["km"] / 10_000,
            y=math.log(clean),
            w=0.5 ** (age / cfg.half_life_days),
        ))
    return out


def _pooled_beta(groups: dict[int, list[_Point]], cfg: Config) -> float | None:
    """Aynı modelin farklı yıllarını, her yılı kendi medyanına göre merkezleyerek birleştirir."""
    xs, ys = [], []
    for pts in groups.values():
        if len(pts) < 3:
            continue
        mx = weighted_median([p.x for p in pts])
        my = weighted_median([p.y for p in pts])
        xs += [p.x - mx for p in pts]
        ys += [p.y - my for p in pts]
    if len(xs) < cfg.min_n_beta:
        return None
    slope = theil_sen_slope(xs, ys)
    return None if slope is None else -slope


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def compute_reference(conn: sqlite3.Connection, key: str, year: int,
                      as_of: date | None = None, cfg: Config = DEFAULT_CONFIG,
                      ) -> Reference | None:
    as_of = as_of or date.today()
    groups = _points(conn, key, None, as_of, cfg)
    pts = groups.get(year, [])
    if len(pts) < cfg.min_n_reference:
        return None

    # 1) km katsayısı
    beta, source = None, "default"
    if len(pts) >= cfg.min_n_beta:
        slope = theil_sen_slope([p.x for p in pts], [p.y for p in pts])
        if slope is not None:
            beta, source = -slope, "group"
    if beta is None:
        beta = _pooled_beta(groups, cfg)
        source = "pooled" if beta is not None else "default"
    if beta is None:
        beta = cfg.default_km_beta
    beta = _clamp(beta, cfg.km_beta_min, cfg.km_beta_max)

    # 2) θ ve σ; bir tur aykırı değer ayıklama
    kept = pts
    for _ in range(2):
        ws = [p.w for p in kept]
        mx = weighted_median([p.x for p in kept], ws)
        adj = [p.y + beta * (p.x - mx) for p in kept]
        theta = weighted_median(adj, ws)
        resid = [a - theta for a in adj]
        sigma = max(1.4826 * weighted_median([abs(r) for r in resid], ws), cfg.sigma_floor)
        inliers = [p for p, r in zip(kept, resid) if abs(r) / sigma <= cfg.outlier_z]
        if len(inliers) == len(kept) or len(inliers) < cfg.min_n_reference:
            break
        kept = inliers

    return Reference(
        model_key=key, year=year, computed_at=as_of.isoformat(), ln_median=theta,
        median_km=mx, km_beta=beta, beta_source=source, sigma=sigma, n=len(kept),
        new_price=db.new_car_price(conn, key, as_of.strftime("%Y-%m")),
    )


def build_references(conn: sqlite3.Connection, as_of: date | None = None,
                     cfg: Config = DEFAULT_CONFIG) -> list[Reference]:
    """Tüm model/yıl grupları için referans tablosunu yeniden hesaplar ve kaydeder."""
    as_of = as_of or date.today()
    refs = []
    groups = conn.execute("SELECT DISTINCT model_key, year FROM listings").fetchall()
    for g in groups:
        ref = compute_reference(conn, g["model_key"], g["year"], as_of, cfg)
        if ref is None:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO reference VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ref.model_key, ref.year, ref.computed_at, ref.ln_median, ref.median_km,
             ref.km_beta, ref.beta_source, ref.sigma, ref.n, ref.new_price),
        )
        refs.append(ref)
    conn.commit()
    return refs


def load_reference(conn: sqlite3.Connection, key: str, year: int) -> Reference | None:
    row = conn.execute(
        "SELECT * FROM reference WHERE model_key = ? AND year = ?", (key, year)
    ).fetchone()
    return Reference(**dict(row)) if row else None


# --------------------------------------------------------------------------- #
# Değerleme
# --------------------------------------------------------------------------- #


@dataclass
class Valuation:
    estimate: float             # Tahmini perakende ilan değeri
    realistic_sale: float       # Pazarlık sonrası beklenen satış
    dealer_buy: float           # Galeri / hızlı satış alım fiyatı
    ratio: float | None         # ilan fiyatı / tahmin
    z: float | None
    label: str                  # firsat / supheli / normal / pahali / degerleme
    reference: Reference

    def summary(self) -> str:
        r = self.reference
        lines = [
            f"Tahmini ilan değeri : {tl(self.estimate)} TL",
            f"Gerçekçi satış      : {tl(self.realistic_sale)} TL",
            f"Galeri alım         : {tl(self.dealer_buy)} TL",
        ]
        if self.ratio is not None:
            lines.append(f"İlan / tahmin       : {self.ratio:.3f}  (z = {self.z:+.2f})  -> {self.label}")
        lines.append(
            f"Referans: n={r.n}, medyan={tl(r.median_price)} TL @ {tl(r.median_km * 10_000)} km, "
            f"β={r.km_beta:.4f} ({r.beta_source}), σ={r.sigma:.3f}"
        )
        if r.new_price:
            lines.append(f"Kalıntı oranı       : %{self.estimate / r.new_price * 100:.1f} (sıfır {tl(r.new_price)} TL)")
        return "\n".join(lines)


def valuate(listing: Listing, ref: Reference, cfg: Config = DEFAULT_CONFIG) -> Valuation:
    x = listing.km / 10_000
    ln_base = ref.ln_median - ref.km_beta * (x - ref.median_km)
    base = math.exp(ln_base)
    estimate = base * damage_factor(listing, cfg, value_hint=base) * feature_factor(listing, cfg)
    realistic = estimate * (1 - cfg.bargain_ratio)
    dealer = realistic * (1 - cfg.dealer_margin)

    ratio = z = None
    label = "degerleme"
    if listing.price:
        ratio = listing.price / estimate
        z = math.log(ratio) / ref.sigma
        if z <= cfg.z_suspicious:
            label = "supheli"
        elif z <= cfg.z_opportunity:
            label = "firsat"
        elif z >= cfg.z_expensive:
            label = "pahali"
        else:
            label = "normal"
    return Valuation(estimate, realistic, dealer, ratio, z, label, ref)
