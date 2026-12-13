"""sahibinden toplayıcısı testleri.

HTML örnekleri SENTETİKTİR: sitenin bilinen yapısını taklit eder, canlı sayfadan
alınmadı. Gerçek sayfa kaydedildiğinde tests/fixtures altına eklenmelidir.
"""

from datetime import date
from urllib.parse import parse_qs, urlsplit

import pytest

from firsat import db
from firsat.collectors.sahibinden import (
    Blocked,
    BudgetExhausted,
    SahibindenScanner,
    ScanConfig,
    Search,
    Settings,
)
from firsat.collectors.sahibinden_parse import (
    mask_phones,
    page_state,
    parse_detail_page,
    parse_number,
    parse_search_page,
    parse_tr_date,
)

TODAY = date(2026, 12, 12)


def search_html(rows: list[tuple]) -> str:
    """rows: (id, model, yıl, km, renk, fiyat)"""
    body = "".join(
        f"""<tr class="searchResultsItem" data-id="{i}">
          <td class="searchResultsLargeThumbnail"><img></td>
          <td class="searchResultsTagAttributeValue">{model}</td>
          <td class="searchResultsTitleValue"><a class="classifiedTitle" href="/ilan/vasita-{i}/detay">Temiz {model}</a></td>
          <td class="searchResultsAttributeValue">{yil}</td>
          <td class="searchResultsAttributeValue">{km:,}</td>
          <td class="searchResultsAttributeValue">{renk}</td>
          <td class="searchResultsPriceValue"><span>{fiyat:,} TL</span></td>
          <td class="searchResultsDateValue"><span>10 Aralık</span><span>2026</span></td>
          <td class="searchResultsLocationValue">İstanbul<br>Kadıköy</td>
        </tr>""".replace(",", ".")
        for i, model, yil, km, renk, fiyat in rows
    )
    return f"""<html><head><title>Fiat Egea</title></head><body>
      <table id="searchResultsTable"><thead><tr>
        <td></td><td>Model</td><td>İlan Başlığı</td><td>Yıl</td><td>KM</td><td>Renk</td>
        <td>Fiyat</td><td>İlan Tarihi</td><td>İl / İlçe</td>
      </tr></thead><tbody>{body}</tbody></table></body></html>"""


DETAIL_HTML = """<html><body>
<div class="classifiedInfo">
  <h3>745.000 TL</h3>
  <ul class="classifiedInfoList">
    <li><strong>İlan No</strong><span>123</span></li>
    <li><strong>İlan Tarihi</strong><span>08 Aralık 2026</span></li>
    <li><strong>Marka</strong><span>Fiat</span></li>
    <li><strong>Seri</strong><span>Egea</span></li>
    <li><strong>Model</strong><span>1.4 Fire Urban</span></li>
    <li><strong>Yakıt Tipi</strong><span>Benzin</span></li>
    <li><strong>Vites</strong><span>Manuel</span></li>
    <li><strong>Ağır Hasar Kayıtlı</strong><span>Hayır</span></li>
    <li><strong>Kimden</strong><span>Sahibinden</span></li>
  </ul>
</div>
<div id="classifiedDescription">Araç temiz. 2 parça lokal boya var, tramer 18.500 TL.
Bilgi için 0532 123 45 67 arayın.</div>
</body></html>"""

BLOCK_HTML = "<html><head><title>Olağan dışı erişim</title></head><body>Robot olmadığınızı doğrulayın</body></html>"


# --------------------------------------------------------------------------- #
# Ayrıştırma
# --------------------------------------------------------------------------- #


def test_small_parsers():
    assert parse_number("4.350.000 TL") == 4_350_000
    assert parse_number("") is None
    assert parse_tr_date("12 Aralık 2026") == date(2026, 12, 12)
    assert parse_tr_date("10 Aralık") is None
    assert "[telefon]" in mask_phones("tel: 0532 123 45 67")


def test_parse_search_page():
    html = search_html([("101", "1.4 Fire Urban", 2019, 98000, "Beyaz", 745000)])
    assert page_state(html) == "results"
    (row,) = parse_search_page(html)
    assert row.source_id == "101"
    assert row.trim == "1.4 Fire Urban"
    assert (row.year, row.km, row.price) == (2019, 98_000, 745_000)
    assert row.color == "Beyaz" and row.city == "İstanbul"
    assert row.url == "https://www.sahibinden.com/ilan/vasita-101/detay"


def test_parse_detail_page_masks_phone_and_reads_damage():
    d = parse_detail_page(DETAIL_HTML)
    assert d.info["Model"] == "1.4 Fire Urban"
    assert d.price == 745_000
    assert d.painted_parts == 2 and d.replaced_parts == 0
    assert d.tramer_tl == 18_500
    assert not d.heavy_damage
    assert "0532" not in d.description and "[telefon]" in d.description


def test_page_states():
    assert page_state(BLOCK_HTML) == "blocked"
    assert page_state(search_html([])) == "empty"
    assert page_state("<html><body>bambaşka</body></html>") == "unknown"


# --------------------------------------------------------------------------- #
# Tarayıcı mantığı (sahte site)
# --------------------------------------------------------------------------- #


class FakeSite:
    """URL parametrelerine göre sahte sayfa döndürür ve istekleri sayar."""

    def __init__(self, listings: list[tuple], page_size: int = 2, blocked: bool = False):
        self.listings = listings          # (id, model, yıl, km, renk, fiyat)
        self.page_size = page_size
        self.blocked = blocked
        self.urls: list[str] = []

    def fetch(self, url: str) -> str:
        self.urls.append(url)
        if self.blocked:
            return BLOCK_HTML
        if "/ilan/" in url:
            return DETAIL_HTML
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        lo, hi = int(q.get("price_min", 0)), int(q.get("price_max", 10**9))
        rows = [r for r in self.listings if lo <= r[5] <= hi]
        if q.get("sorting") == "date_desc":
            rows = sorted(rows, key=lambda r: -int(r[0]))   # büyük id = yeni ilan
        else:
            rows = sorted(rows, key=lambda r: r[5])
        off = int(q.get("pagingOffset", 0))
        return search_html(rows[off: off + self.page_size])


def _cfg(**settings) -> ScanConfig:
    s = Settings(page_size=2, delay_min=0, delay_max=0, fetch_details=False, **settings)
    return ScanConfig(s, [Search("egea", "Fiat", "Egea", "https://www.sahibinden.com/fiat-egea",
                                 500_000, 1_000_000, 250_000)])


def _rows(n: int, start: int = 1, price: int = 700_000) -> list[tuple]:
    return [(str(i), "1.4 Fire Urban", 2019, 90_000 + i, "Beyaz", price + i * 1000)
            for i in range(start, start + n)]


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "t.db")


def _scanner(conn, site, cfg, today=TODAY, **kw):
    return SahibindenScanner(conn, site, cfg, today=today, interactive=False,
                             sleep=lambda s: None, log=lambda m: None, **kw)


def test_full_scan_covers_all_bands_and_marks_removed(conn):
    site = FakeSite(_rows(5) + [("50", "1.4 Fire Urban", 2018, 120_000, "Gri", 900_000)])
    stats = _scanner(conn, site, _cfg()).run_full()
    assert stats.new == 6
    assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 6
    # Döngü bitti, ilerleme tablosu temizlendi
    assert conn.execute("SELECT COUNT(*) FROM full_scan_progress").fetchone()[0] == 0

    # Ertesi hafta: id=50 kalkmış, id=3'ün fiyatı düşmüş
    site.listings = [r if r[0] != "3" else (*r[:5], 650_000) for r in _rows(5)]
    stats = _scanner(conn, site, _cfg(), today=date(2026, 12, 19)).run_full()
    assert stats.removed == 1
    status = dict(conn.execute("SELECT source_id, status FROM listings").fetchall())
    assert status["50"] == "removed" and status["3"] == "active"
    hist = conn.execute("SELECT COUNT(*) FROM price_history ph JOIN listings l "
                        "ON l.id = ph.listing_id WHERE l.source_id = '3'").fetchone()[0]
    assert hist == 2


def test_incremental_stops_when_page_fully_known(conn):
    site = FakeSite(_rows(10))
    _scanner(conn, site, _cfg()).run_full()
    site.listings = _rows(10) + _rows(1, start=11)   # bir yeni ilan
    site.urls.clear()
    stats = _scanner(conn, site, _cfg(), today=date(2026, 12, 13)).run_incremental()
    assert stats.new == 1
    assert len(site.urls) == 2      # 1. sayfada yeni var, 2. sayfa tamamen bilinen -> dur


def test_budget_is_respected_and_full_scan_resumes(conn):
    site = FakeSite(_rows(8))
    with pytest.raises(BudgetExhausted):
        _scanner(conn, site, _cfg(daily_page_budget=2)).run_full()
    assert len(site.urls) == 2
    pending = conn.execute("SELECT COUNT(*) FROM full_scan_progress WHERE done = 0").fetchone()[0]
    assert pending > 0
    # Ertesi gün kaldığı yerden devam eder ve döngüyü bitirir
    _scanner(conn, site, _cfg(), today=date(2026, 12, 13)).run_full()
    assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 8
    assert conn.execute("SELECT COUNT(*) FROM full_scan_progress").fetchone()[0] == 0


def test_blocked_page_stops_unattended_run(conn):
    with pytest.raises(Blocked):
        _scanner(conn, FakeSite(_rows(3), blocked=True), _cfg()).run_incremental()


def test_details_fetched_for_new_listings(conn):
    site = FakeSite(_rows(2))
    cfg = _cfg()
    cfg.settings.fetch_details = True
    stats = _scanner(conn, site, cfg).run_incremental()
    assert stats.details == 2
    row = conn.execute("SELECT * FROM listings WHERE source_id = '1'").fetchone()
    assert row["detail_fetched"] == 1
    assert row["painted_parts"] == 2 and row["tramer_tl"] == 18_500
    assert row["transmission"] == "Manuel" and row["seller_type"] == "Sahibinden"
    assert row["model_key"] == "fiat|egea|1.4 fire urban"


class ClearingSite(FakeSite):
    """İlk istekte doğrulama sayfası gösterir, beklenince kendiliğinden geçer."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.rechecks = 0

    def fetch(self, url):
        if not self.urls:
            self.urls.append(url)
            self._last = url
            return BLOCK_HTML
        return super().fetch(url)

    def recheck(self, wait_s):
        self.rechecks += 1
        return super().fetch(self._last)


def test_challenge_that_clears_by_itself_continues(conn):
    site = ClearingSite(_rows(1))
    stats = _scanner(conn, site, _cfg()).run_incremental()
    assert site.rechecks == 1
    assert stats.new == 1


def test_persistent_challenge_notifies_and_cools_down(conn):
    from datetime import datetime
    messages = []
    clock = [datetime(2026, 12, 12, 10, 0)]
    site = FakeSite(_rows(3), blocked=True)
    sc = _scanner(conn, site, _cfg(), notify=messages.append, now=lambda: clock[0])
    with pytest.raises(Blocked):
        sc.run_incremental()
    assert len(messages) == 1 and "doğrulama" in messages[0]
    requests_before = len(site.urls)

    # 2 saat sonra: soğuma sürüyor, siteye hiç istek atılmaz
    clock[0] = datetime(2026, 12, 12, 12, 0)
    site.blocked = False
    with pytest.raises(Blocked):
        _scanner(conn, site, _cfg(), now=lambda: clock[0]).run_incremental()
    assert len(site.urls) == requests_before

    # 7 saat sonra: soğuma bitti, tarama normal devam eder
    clock[0] = datetime(2026, 12, 12, 17, 0)
    stats = _scanner(conn, site, _cfg(), now=lambda: clock[0]).run_incremental()
    assert stats.new == 3


def test_tramer_text_without_number_does_not_crash():
    html = DETAIL_HTML.replace("tramer 18.500 TL", "tramer kaydı yok. Aracım temiz")
    assert parse_detail_page(html).tramer_tl == 0.0
    html = DETAIL_HTML.replace("tramer 18.500 TL", "Tramer: 12 bin")
    assert parse_detail_page(html).tramer_tl == 12_000


def test_inspect_html_summarizes_structure():
    from firsat.collectors.inspect_html import inspect
    out = inspect(search_html(_rows(4)))
    assert "İlan kartı/satırı adayı" in out and "searchResultsItem" in out
    out = inspect(DETAIL_HTML)
    assert "'İlan No' yolu" in out and "0532" not in out


# --------------------------------------------------------------------------- #
# Gerçek sayfa yapısı (tests/fixtures)
# --------------------------------------------------------------------------- #

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def test_real_detail_structure():
    d = parse_detail_page((FIXTURES / "detay_gercek_yapi.html").read_text(encoding="utf-8"))
    assert d.price == 1_029_000
    assert d.info["Model"] == "1.6 Multijet Easy"
    assert d.info["Yakıt / Motor Tipi"] == "Dizel"
    assert d.info["Vites"] == "Otomatik"
    assert d.info["Kimden"] == "Galeriden"
    assert parse_tr_date(d.info["İlan Tarihi"]) == date(2026, 12, 12)
    # Diyagram: sağ arka kapı, sağ arka çamurluk, bagaj kapağı boyalı
    assert (d.painted_parts, d.replaced_parts, d.damage_source) == (3, 0, "diyagram")
    assert not d.heavy_damage
    assert "0532" not in d.description


def test_login_page_is_recognized():
    html = ("<html><head><title>sahibinden.com Giriş</title></head><body>"
            "<form><input type='text' name='username'><input type='password'></form></body></html>")
    assert page_state(html) == "login"


def test_login_page_stops_unattended_run(conn):
    from firsat.collectors.sahibinden import LoginRequired
    login = ("<html><head><title>sahibinden.com Giriş</title></head><body>"
             "<input type='password'></body></html>")

    class LoginSite(FakeSite):
        def fetch(self, url):
            self.urls.append(url)
            return login

    msgs = []
    with pytest.raises(LoginRequired):
        _scanner(conn, LoginSite(_rows(1)), _cfg(), notify=msgs.append).run_incremental()
    assert msgs and "giriş" in msgs[0]
