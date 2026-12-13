"""sahibinden.com toplayıcısı.

Kişisel kullanım için, kullanıcının KENDİ bilgisayarında, insan hızında çalışır:

* Sayfalar arasında rastgele 8–20 sn bekler ve günlük sayfa bütçesini aşmaz.
* Gerçek (görünür) bir tarayıcı kullanır. Doğrulama sayfası çıkarsa hiçbir şeye
  tıklamaz ve atlatmaya çalışmaz: birkaç kez bekleyip sayfanın kendiliğinden
  geçip geçmediğine bakar (bazı kontroller birkaç saniyede kendi kendine biter).
  Geçmezse bildirim gönderir, siteye birkaç saat hiç istek atmaz (soğuma) ve
  durur; etkileşimli modda kullanıcının pencerede çözmesini de bekleyebilir.
* Satıcı adı ve telefon okunmaz; açıklamadaki telefonlar maskelenir.

İki mod vardır:

* full (tam): Fiyat aralığı bantlara bölünür, çünkü site bir arama için sınırlı
  sayıda sayfa gösterir. Bütçe biterse kalan bantlar sonraki çalıştırmaya
  kalır. Tüm bantlar bitince döngü boyunca hiç görülmeyen ilanlar 'kalktı'
  olarak işaretlenir.
* incremental (artımlı): En yeni ilanlar sıralamasının ilk sayfalarına bakar.
  Bir sayfadaki ilanların hepsi zaten biliniyorsa durur.

Yeni ilanların detay sayfası da (hasar, tramer, vites, satıcı tipi) bütçe
elverdikçe okunur. Detayı okunmamış ilanlar fırsat olarak bildirilmez.
"""

from __future__ import annotations

import random
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .. import db
from ..models import Listing
from .sahibinden_parse import (
    SearchRow,
    page_state,
    parse_detail_page,
    parse_search_page,
    parse_tr_date,
)

SOURCE = "sahibinden"


# --------------------------------------------------------------------------- #
# Yapılandırma
# --------------------------------------------------------------------------- #


@dataclass
class Search:
    name: str
    brand: str
    series: str
    url: str
    price_min: int
    price_max: int
    band_width: int

    def bands(self) -> list[tuple[int, int]]:
        out, lo = [], self.price_min
        while lo < self.price_max:
            hi = min(lo + self.band_width, self.price_max)
            out.append((lo, hi))
            lo = hi + 1
        return out


@dataclass
class Settings:
    delay_min: float = 8.0
    delay_max: float = 20.0
    daily_page_budget: int = 300
    page_size: int = 50
    max_pages_per_query: int = 20
    incremental_max_pages: int = 5
    fetch_details: bool = True
    max_details_per_run: int = 150
    challenge_wait_s: float = 15.0      # Doğrulama sayfasında her kontrol öncesi bekleme
    challenge_checks: int = 2           # Kendiliğinden geçti mi diye kaç kez bakılacak
    cooldown_hours: float = 6.0         # Geçmezse siteye bu kadar süre istek atılmaz


@dataclass
class ScanConfig:
    settings: Settings
    searches: list[Search] = field(default_factory=list)


def load_config(path: str | Path) -> ScanConfig:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    a = raw.get("ayarlar", {})
    settings = Settings(
        delay_min=a.get("bekleme_min_sn", 8.0),
        delay_max=a.get("bekleme_max_sn", 20.0),
        daily_page_budget=a.get("gunluk_sayfa_butcesi", 300),
        page_size=a.get("sayfa_boyutu", 50),
        max_pages_per_query=a.get("sorgu_basina_max_sayfa", 20),
        incremental_max_pages=a.get("artimli_max_sayfa", 5),
        fetch_details=a.get("ilan_detayi", True),
        max_details_per_run=a.get("calisma_basina_max_detay", 150),
        challenge_wait_s=a.get("dogrulama_bekleme_sn", 15.0),
        challenge_checks=a.get("dogrulama_kontrol_sayisi", 2),
        cooldown_hours=a.get("engel_sonrasi_bekleme_saat", 6.0),
    )
    searches = [
        Search(
            name=s["ad"], brand=s["marka"], series=s["seri"], url=s["url"],
            price_min=s["fiyat_min"], price_max=s["fiyat_max"],
            band_width=s.get("bant_genisligi", 50_000),
        )
        for s in raw.get("arama", [])
    ]
    return ScanConfig(settings, searches)


def build_url(base: str, **params) -> str:
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query))
    query.update({k: str(v) for k, v in params.items() if v is not None})
    return urlunsplit(parts._replace(query=urlencode(query)))


# --------------------------------------------------------------------------- #
# Tarayıcı
# --------------------------------------------------------------------------- #


class Fetcher(Protocol):
    def fetch(self, url: str) -> str: ...


class BrowserFetcher:
    """Playwright ile gerçek bir Chromium penceresi açar (kalıcı profil).

    Profil klasörü sayesinde çerezler kalır; istenirse kullanıcı aynı pencerede
    siteye kendi hesabıyla giriş yapabilir.
    """

    def __init__(self, profile_dir: str | Path = "~/.firsat/tarayici", headless: bool = False):
        self.profile_dir = Path(profile_dir).expanduser()
        self.headless = headless
        self._pw = self._ctx = self._page = None

    def __enter__(self) -> BrowserFetcher:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover
            raise SystemExit(
                "Playwright kurulu değil: pip install -e '.[toplayici]' && playwright install chromium"
            ) from exc
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(
            str(self.profile_dir), headless=self.headless,
            locale="tr-TR", timezone_id="Europe/Istanbul",
        )
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def __exit__(self, *exc) -> None:
        if self._ctx:
            self._ctx.close()
        if self._pw:
            self._pw.stop()

    def fetch(self, url: str) -> str:
        self._page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        self._page.wait_for_timeout(1500)
        return self._page.content()

    def open(self, url: str) -> None:
        self._page.goto(url, wait_until="domcontentloaded", timeout=60_000)

    def recheck(self, wait_s: float) -> str:
        """Hiçbir şeye dokunmadan bekler ve sayfanın o anki halini döner."""
        self._page.wait_for_timeout(int(wait_s * 1000))
        return self._page.content()


# --------------------------------------------------------------------------- #
# Tarayıcı mantığı
# --------------------------------------------------------------------------- #


class Blocked(Exception):
    """Site doğrulama/engel sayfası gösterdi."""


class LoginRequired(Exception):
    """Site giriş sayfasına yönlendirdi."""


class BudgetExhausted(Exception):
    """Günlük sayfa bütçesi doldu."""


class UnrecognizedPage(Exception):
    """Sayfa ne sonuç ne boş ne engel; muhtemelen seçiciler güncellenmeli."""


@dataclass
class ScanStats:
    pages: int = 0
    new: int = 0
    updated: int = 0
    details: int = 0
    removed: int = 0
    warnings: list[str] = field(default_factory=list)


class SahibindenScanner:
    def __init__(self, conn, fetcher: Fetcher, config: ScanConfig, *,
                 today: date | None = None, interactive: bool = True,
                 debug_dir: str | Path | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] = print,
                 notify: Callable[[str], None] | None = None,
                 now: Callable[[], datetime] = datetime.now):
        self.conn = conn
        self.fetcher = fetcher
        self.cfg = config
        self.s = config.settings
        self.today = today or date.today()
        self.interactive = interactive
        self.debug_dir = Path(debug_dir) if debug_dir else None
        self.sleep = sleep
        self.log = log
        self.notify = notify
        self.now = now
        self.stats = ScanStats()
        self._details_left = self.s.max_details_per_run if self.s.fetch_details else 0
        self._first_request = True
        self._detail_failures = 0

    # --- istek katmanı ---------------------------------------------------- #

    def _get(self, url: str, kind: str) -> str:
        if db.pages_fetched_today(self.conn, SOURCE, self.today) >= self.s.daily_page_budget:
            raise BudgetExhausted()
        if not self._first_request:
            self.sleep(random.uniform(self.s.delay_min, self.s.delay_max))
        self._first_request = False
        html = self.fetcher.fetch(url)
        db.count_page_fetch(self.conn, SOURCE, self.today)
        self.stats.pages += 1

        state = page_state(html) if kind == "search" else _detail_state(html)
        if state == "login":
            self._save_debug(html, "giris")
            msg = ("🔑 sahibinden.com giriş istiyor. `firsat login` ile botun tarayıcısında "
                   "bir kez giriş yapın.")
            if self.notify:
                self.notify(msg)
            if not self.interactive:
                raise LoginRequired(url)
            input("\n" + msg + "\nŞimdi açık pencerede giriş yapıp Enter'a basabilirsiniz... ")
            html = self.fetcher.fetch(url)
            state = page_state(html) if kind == "search" else _detail_state(html)
            if state == "login":
                raise LoginRequired(url)
        if state == "blocked":
            html, state = self._wait_out_challenge(url, kind)
        if state == "blocked":
            self._save_debug(html, "engel")
            until = self.now() + timedelta(hours=self.s.cooldown_hours)
            db.set_blocked_until(self.conn, SOURCE, until)
            msg = (f"⚠️ sahibinden.com doğrulama istedi ve kendiliğinden geçmedi. "
                   f"Tarama durdu; {until:%d.%m %H:%M} öncesinde siteye istek atılmayacak.")
            if self.notify:
                self.notify(msg)
            if not self.interactive:
                raise Blocked(url)
            input("\n" + msg + "\nİsterseniz tarayıcı penceresinde doğrulamayı kendiniz tamamlayıp "
                  "Enter'a basın (durdurmak için Ctrl+C)... ")
            db.set_blocked_until(self.conn, SOURCE, None)
            html = self.fetcher.fetch(url)
            state = page_state(html) if kind == "search" else _detail_state(html)
            if state == "blocked":
                raise Blocked(url)
        if state == "unknown":
            path = self._save_debug(html, "tanimsiz")
            raise UnrecognizedPage(f"{url} tanınamadı; HTML kaydedildi: {path}")
        return html

    def _wait_out_challenge(self, url: str, kind: str) -> tuple[str, str]:
        """Doğrulama sayfasının kendiliğinden geçmesini bekler; hiçbir şeye tıklamaz."""
        html, state = "", "blocked"
        for i in range(self.s.challenge_checks):
            self.log(f"  Doğrulama sayfası; {self.s.challenge_wait_s:.0f} sn bekleniyor "
                     f"({i + 1}/{self.s.challenge_checks})")
            recheck = getattr(self.fetcher, "recheck", None)
            if recheck:
                html = recheck(self.s.challenge_wait_s)
            else:
                self.sleep(self.s.challenge_wait_s)
                html = self.fetcher.fetch(url)
            state = page_state(html) if kind == "search" else _detail_state(html)
            if state != "blocked":
                self.log("  Doğrulama sayfası kendiliğinden geçti, devam ediliyor.")
                break
        return html, state

    def _check_cooldown(self) -> None:
        until = db.get_blocked_until(self.conn, SOURCE)
        if until and self.now() < until:
            raise Blocked(f"Önceki engelden sonraki bekleme süresi {until:%d.%m %H:%M}'de bitiyor")

    def _save_debug(self, html: str, tag: str) -> Path | None:
        if not self.debug_dir:
            return None
        self.debug_dir.mkdir(parents=True, exist_ok=True)
        path = self.debug_dir / f"{tag}-{int(time.time())}.html"
        path.write_text(html, encoding="utf-8")
        return path

    # --- ilan işleme ------------------------------------------------------ #

    def _handle_row(self, search: Search, row: SearchRow) -> bool:
        """Satırı kaydeder. Yeni ilansa True döner."""
        if not row.price or not row.year:
            return False
        known = db.get_listing_price(self.conn, SOURCE, row.source_id)
        if known is not None:
            db.touch_listing(self.conn, SOURCE, row.source_id, row.price, self.today, row.km)
            self.stats.updated += 1
            return False
        db.upsert_listing(self.conn, Listing(
            brand=search.brand, model=search.series, trim=row.trim, year=row.year,
            km=row.km or 0, price=row.price, source=SOURCE, source_id=row.source_id,
            color=row.color, city=row.city, listed_at=row.listed_at, url=row.url,
            title=row.title,
        ), self.today)
        self.stats.new += 1
        self._fetch_detail(row.source_id, row.url)
        return True

    def _fetch_detail(self, source_id: str, url: str) -> None:
        if self._details_left <= 0:
            return
        self._details_left -= 1
        try:
            html = self._get(url, "detail")
        except UnrecognizedPage as exc:
            # Tek bir ilan kalkmış olabilir; art arda başarısızlık ise seçiciler bozuk demektir
            self._detail_failures += 1
            self.stats.warnings.append(f"Detay okunamadı: {exc}")
            self.conn.execute(
                "UPDATE listings SET detail_fetched = -1 WHERE source = ? AND source_id = ?",
                (SOURCE, source_id))
            self.conn.commit()
            if self._detail_failures >= 3:
                raise
            return
        self._detail_failures = 0
        d = parse_detail_page(html)
        info = d.info
        db.apply_detail(
            self.conn, SOURCE, source_id,
            trim=info.get("Model") or None,
            fuel=info.get("Yakıt / Motor Tipi") or info.get("Yakıt Tipi") or info.get("Yakıt", ""),
            transmission=info.get("Vites Tipi") or info.get("Vites", ""),
            seller_type=info.get("Kimden", ""),
            painted_parts=d.painted_parts, replaced_parts=d.replaced_parts,
            tramer_tl=d.tramer_tl, heavy_damage=d.heavy_damage,
            description=d.description,
            listed_at=parse_tr_date(info.get("İlan Tarihi", "")),
        )
        self.stats.details += 1
        self.conn.commit()

    def _query_pages(self, search: Search, max_pages: int, stop_when_all_known: bool,
                     **params) -> bool:
        """Bir sorgunun sayfalarını gezer. Son sayfaya ulaşıldıysa True döner."""
        for page in range(max_pages):
            url = build_url(search.url, pagingOffset=page * self.s.page_size,
                            pagingSize=self.s.page_size, **params)
            rows = parse_search_page(self._get(url, "search"))
            new = sum(self._handle_row(search, r) for r in rows)
            self.conn.commit()
            self.log(f"  {search.name} s.{page + 1}: {len(rows)} ilan, {new} yeni")
            if len(rows) < self.s.page_size:
                return True
            if stop_when_all_known and new == 0:
                return True
        return False

    # --- modlar ----------------------------------------------------------- #

    def run_incremental(self) -> ScanStats:
        self._check_cooldown()
        for search in self.cfg.searches:
            self.log(f"[artımlı] {search.name}")
            self._query_pages(search, self.s.incremental_max_pages, True,
                              sorting="date_desc", price_min=search.price_min,
                              price_max=search.price_max)
        self._backfill_details()
        return self.stats

    def run_full(self) -> ScanStats:
        self._check_cooldown()
        for search in self.cfg.searches:
            bands = self._open_cycle(search)
            for lo, hi, cycle_started in bands:
                self.log(f"[tam] {search.name} {lo:,}–{hi:,} TL".replace(",", "."))
                reached_end = self._query_pages(search, self.s.max_pages_per_query, False,
                                                sorting="price_asc", price_min=lo, price_max=hi)
                if not reached_end:
                    self.stats.warnings.append(
                        f"{search.name} {lo}-{hi}: sayfa sınırına ulaşıldı, bazı ilanlar "
                        "kaçmış olabilir; bant_genisligi değerini küçültün.")
                self.conn.execute(
                    "UPDATE full_scan_progress SET done = 1 WHERE search_name = ? "
                    "AND band_min = ? AND band_max = ?", (search.name, lo, hi))
                self.conn.commit()
            self._close_cycle_if_done(search)
        self._backfill_details()
        return self.stats

    def _open_cycle(self, search: Search) -> list[tuple[int, int, str]]:
        rows = self.conn.execute(
            "SELECT band_min, band_max, cycle_started, done FROM full_scan_progress "
            "WHERE search_name = ?", (search.name,)).fetchall()
        if not rows:
            self.conn.executemany(
                "INSERT INTO full_scan_progress VALUES (?, ?, ?, ?, 0)",
                [(search.name, lo, hi, self.today.isoformat()) for lo, hi in search.bands()])
            self.conn.commit()
            rows = self.conn.execute(
                "SELECT band_min, band_max, cycle_started, done FROM full_scan_progress "
                "WHERE search_name = ?", (search.name,)).fetchall()
        return [(r["band_min"], r["band_max"], r["cycle_started"]) for r in rows if not r["done"]]

    def _close_cycle_if_done(self, search: Search) -> None:
        rows = self.conn.execute(
            "SELECT cycle_started, done FROM full_scan_progress WHERE search_name = ?",
            (search.name,)).fetchall()
        if rows and all(r["done"] for r in rows):
            started = date.fromisoformat(rows[0]["cycle_started"])
            n = db.mark_not_seen_since(self.conn, SOURCE, search.brand, search.series,
                                       started, self.today)
            self.stats.removed += n
            self.conn.execute("DELETE FROM full_scan_progress WHERE search_name = ?",
                              (search.name,))
            self.conn.commit()
            self.log(f"  {search.name}: tam tarama döngüsü bitti, {n} ilan kalktı olarak işaretlendi")

    def _backfill_details(self) -> None:
        """Önceki çalıştırmalardan detayı eksik kalan ilanları tamamlar."""
        if self._details_left <= 0:
            return
        for r in db.listings_missing_detail(self.conn, SOURCE, self._details_left):
            self._fetch_detail(r["source_id"], r["url"])


def _detail_state(html: str) -> str:
    from .sahibinden_parse import BLOCK_HINTS, SELECTORS, BeautifulSoup, is_login_page
    soup = BeautifulSoup(html, "html.parser")
    if soup.select(SELECTORS["detail_info_items"]):
        return "results"
    if is_login_page(soup):
        return "login"
    low = soup.get_text(" ", strip=True).casefold()
    if any(h in low for h in BLOCK_HINTS):
        return "blocked"
    return "unknown"
