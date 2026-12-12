"""CSV'den ilan okuyan toplayıcı (elle derlenen veri ve testler için)."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import date
from pathlib import Path

from ..models import Listing
from .base import Collector

_TRUE = {"1", "true", "evet", "var", "yes"}


def _int(v: str | None) -> int:
    return int(float(v)) if v not in (None, "") else 0


def _float(v: str | None) -> float:
    return float(v) if v not in (None, "") else 0.0


class CsvCollector(Collector):
    """Başlıkları Listing alan adlarıyla aynı olan bir CSV dosyasını okur.

    `features` sütunu ';' ile ayrılmış liste, `listed_at` YYYY-MM-DD biçimindedir.
    '#' ile başlayan satırlar yorum kabul edilir.
    """

    def __init__(self, path: str | Path, source: str = "csv"):
        self.path = Path(path)
        self.source = source

    def collect(self) -> Iterator[Listing]:
        with self.path.open(encoding="utf-8") as fh:
            rows = csv.DictReader(line for line in fh if not line.lstrip().startswith("#"))
            for i, r in enumerate(rows, start=1):
                yield Listing(
                    brand=r["brand"], model=r["model"], trim=r["trim"],
                    year=_int(r["year"]), km=_int(r["km"]),
                    price=_float(r.get("price")) or None,
                    source=r.get("source") or self.source,
                    source_id=r.get("source_id") or f"{self.path.stem}-{i}",
                    fuel=r.get("fuel", ""), transmission=r.get("transmission", ""),
                    color=r.get("color", ""), seller_type=r.get("seller_type", ""),
                    city=r.get("city", ""),
                    painted_parts=_int(r.get("painted_parts")),
                    replaced_parts=_int(r.get("replaced_parts")),
                    tramer_tl=_float(r.get("tramer_tl")),
                    heavy_damage=(r.get("heavy_damage") or "").strip().casefold() in _TRUE,
                    features=[f.strip() for f in (r.get("features") or "").split(";") if f.strip()],
                    listed_at=date.fromisoformat(r["listed_at"]) if r.get("listed_at") else None,
                    url=r.get("url", ""), title=r.get("title", ""),
                )
