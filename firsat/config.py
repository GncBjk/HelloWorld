"""Değerleme katsayıları ve eşikler.

Buradaki hasar ve donanım katsayıları BAŞLANGIÇ tahminleridir. Yeterli veri
biriktiğinde regresyonla öğrenilen değerlerle değiştirilmeleri gerekir.
Kilometre katsayısı (beta) ise zaten veriden öğrenilir; buradaki değer yalnızca
veri yetersizken kullanılan yedektir.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    # --- Referans tablosu ---
    window_days: int = 365          # Referansa giren ilanların en fazla yaşı (fiyatlar endekslenir)
    half_life_days: float = 60.0    # Ağırlık yarılanma süresi (yeni ilan daha ağır basar)
    min_n_reference: int = 5        # Bir model/yıl grubu için en az ilan sayısı
    min_n_beta: int = 8             # Grup içinde km katsayısı öğrenmek için en az ilan
    outlier_z: float = 3.0          # Referans hesabında dışlanan aykırı ilan eşiği
    sigma_floor: float = 0.03       # Model hatasının alt sınırı (log ölçeğinde ~%3)

    # --- Kilometre (log fiyat / 10.000 km) ---
    default_km_beta: float = 0.02
    km_beta_min: float = 0.0
    km_beta_max: float = 0.08

    # --- Hasar (çarpan olarak, parça başına) ---
    painted_part_discount: float = 0.01     # Boyalı parça başına
    replaced_part_discount: float = 0.03    # Değişen parça başına
    tramer_ratio_coef: float = 0.35         # (tramer / fiyat) oranının etkisi
    tramer_ratio_cap: float = 0.5
    heavy_damage_factor: float = 0.70       # Ağır hasar kayıtlı

    # --- Donanım primleri (anahtar kelime -> oran) ---
    feature_premiums: dict[str, float] = field(
        default_factory=lambda: {
            "panoramik": 0.005,
            "sunroof": 0.005,
        }
    )

    # --- Fiyat bantları ---
    bargain_ratio: float = 0.04     # İlan -> gerçekçi satış (pazarlık payı)
    dealer_margin: float = 0.10     # Gerçekçi satış -> galeri alım

    # --- Etiketler (z-skoru) ---
    z_opportunity: float = -1.5
    z_suspicious: float = -3.0
    z_expensive: float = 1.5


DEFAULT_CONFIG = Config()
