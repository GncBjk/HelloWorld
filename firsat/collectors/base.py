"""Toplayıcı arayüzü.

Her veri kaynağı (CSV, ilan sitesi, kayıtlı arama e-postaları...) bu arayüzü
uygular. Değerleme tarafı kaynağı bilmez; sadece veritabanına bakar.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator

from ..models import Listing


class Collector(ABC):
    source: str = "unknown"

    @abstractmethod
    def collect(self) -> Iterator[Listing]:
        """İlanları üretir. Her ilanın source ve source_id alanı dolu olmalıdır."""

    @property
    def is_full_scan(self) -> bool:
        """True ise taranan modellerin TÜM ilanları gelmiştir; görülmeyenler 'kalktı' sayılabilir."""
        return False
