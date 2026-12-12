"""Veri modelleri."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date


def normalize(text: str) -> str:
    """Model anahtarları için metni sadeleştirir (büyük/küçük harf, boşluk)."""
    return re.sub(r"\s+", " ", text.strip()).casefold()


def model_key(brand: str, model: str, trim: str) -> str:
    return "|".join(normalize(p) for p in (brand, model, trim))


@dataclass
class Listing:
    """Bir ilan (ya da fiyatı bilinmeyen, değerlenecek bir araç)."""

    brand: str
    model: str
    trim: str                      # Paket / motor, ör. "xDrive25e M Sport"
    year: int
    km: int
    price: float | None = None     # TL; değerlenecek araçta boş olabilir
    source: str = "manual"
    source_id: str = ""
    fuel: str = ""
    transmission: str = ""
    color: str = ""
    seller_type: str = ""          # "galeri" / "sahibinden" / "kurumsal"
    city: str = ""
    painted_parts: int = 0
    replaced_parts: int = 0
    tramer_tl: float = 0.0
    heavy_damage: bool = False
    features: list[str] = field(default_factory=list)
    listed_at: date | None = None
    url: str = ""
    title: str = ""
    description: str = ""          # Telefonları maskelenmiş ilan açıklaması

    @property
    def key(self) -> str:
        return model_key(self.brand, self.model, self.trim)
