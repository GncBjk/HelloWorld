"""sahibinden.com toplayıcısı: HENÜZ UYGULANMADI.

Plan (bkz. README "Veri toplama" bölümü):

* Kişisel kullanım, düşük hız: kullanıcının kendi bilgisayarında ve ev IP'sinde,
  insan hızında, yalnızca seçili modeller için çalışır. Bulut sunucudan çalışmaz;
  site veri merkezi IP'lerini engelliyor.
* İlk gün: seçili modellerin tüm ilanları bir kez (tam tarama, is_full_scan=True).
* Sonraki günler: "en yeni" sıralamasının ilk sayfaları ve/veya sitenin kendi
  "Aramayı Kaydet" e-posta bildirimleri; sadece yeni ve fiyatı değişen ilanlar.
* İsim, telefon gibi kişisel veriler hiç saklanmaz.
* Sitenin kullanım koşulları otomatik erişimi kısıtlıyor; uygulamadan önce
  riskin kullanıcı tarafından değerlendirilmesi gerekir.
"""

from __future__ import annotations

from collections.abc import Iterator

from ..models import Listing
from .base import Collector


class SahibindenCollector(Collector):
    source = "sahibinden"

    def __init__(self, model_queries: list[str]):
        self.model_queries = model_queries

    def collect(self) -> Iterator[Listing]:
        raise NotImplementedError(
            "sahibinden.com toplayıcısı henüz yazılmadı; şimdilik CsvCollector kullanın."
        )
