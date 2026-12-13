"""sahibinden.com sayfalarını ayrıştırma (ağ erişimi yok, sadece HTML -> veri).

UYARI: İlan detay sayfası seçicileri gerçek bir sayfayla doğrulandı (Aralık 2026);
arama sonuç sayfası seçicileri henüz doğrulanmadı. Site değişirse ya da bir alan boş gelirse, sayfayı kaydedip
`firsat parse-html sayfa.html` ile neyin okunduğunu kontrol edin ve
aşağıdaki SELECTORS sözlüğünü güncelleyin.

Kişisel veri (satıcı adı, telefon) bilinçli olarak OKUNMAZ; açıklamadaki
telefon numaraları da maskelenir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup, Tag

BASE_URL = "https://www.sahibinden.com"

SELECTORS = {
    "result_table": "#searchResultsTable",
    "result_header_cells": "#searchResultsTable thead tr td, #searchResultsTable thead tr th",
    "result_rows": "tr.searchResultsItem[data-id]",
    "row_title_link": "a.classifiedTitle",
    "row_price": "td.searchResultsPriceValue",
    "row_date": "td.searchResultsDateValue",
    "row_location": "td.searchResultsLocationValue",
    # Doğrulandı: <dl class="classifiedInfoList"><div class="classifiedInfoItem"><dt>..</dt><dd>..</dd>
    "detail_info_items": ".classifiedInfoList .classifiedInfoItem, ul.classifiedInfoList li",
    "detail_price": "h3.classifiedPriceValue, div.classifiedInfo h3",
    "detail_description": "#classifiedDescription",
    # Doğrulandı: <div class="car-parts"><div class="rear-hood painted-new">...
    "damage_parts": ".car-parts > div",
}

# Parça diyagramındaki durum sınıfları
DAMAGE_CLASSES = {
    "painted-new": "painted",
    "local-painted-new": "local",
    "changed-new": "replaced",
    "original-new": "original",
}

# Engelleme / doğrulama sayfasını tanımak için ipuçları (küçük harfle)
BLOCK_HINTS = (
    "olağan dışı", "olağandışı", "otomatik erişim", "robot olmadığınızı",
    "güvenlik doğrulaması", "captcha", "access denied", "just a moment",
)
LOGIN_TITLE_HINTS = ("giriş", "üye girişi", "login")
EMPTY_HINTS = ("sonuç bulunamadı", "aradığınız kriterlere uygun ilan bulunamadı")

MONTHS = {
    "ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6,
    "temmuz": 7, "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12,
}

_PHONE_RE = re.compile(r"(?:\+?90[\s.-]?)?\(?0?5\d{2}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}")


# --------------------------------------------------------------------------- #
# Küçük ayrıştırıcılar
# --------------------------------------------------------------------------- #


def _text(el: Tag | None) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) if el else ""


def parse_number(text: str) -> int | None:
    """'4.350.000 TL' -> 4350000, '24.000' -> 24000."""
    digits = re.sub(r"[^\d]", "", text.split(",")[0])
    return int(digits) if digits else None


def parse_tr_date(text: str) -> date | None:
    """'12 Aralık 2026' -> date(2026, 12, 12)."""
    m = re.search(r"(\d{1,2})\s+([a-zçğıöşü]+)\s+(\d{4})", text.casefold())
    if not m or m.group(2) not in MONTHS:
        return None
    try:
        return date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def mask_phones(text: str) -> str:
    return _PHONE_RE.sub("[telefon]", text)


def is_login_page(soup: BeautifulSoup) -> bool:
    title = _text(soup.title).casefold()
    has_password = soup.select_one("input[type=password]") is not None
    return has_password and any(h in title for h in LOGIN_TITLE_HINTS)


def page_state(html: str) -> str:
    """'results' / 'empty' / 'blocked' / 'login' / 'unknown'"""
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one(SELECTORS["result_table"]) and soup.select(SELECTORS["result_rows"]):
        return "results"
    low = soup.get_text(" ", strip=True).casefold()
    title = _text(soup.title).casefold()
    if any(h in low or h in title for h in BLOCK_HINTS):
        return "blocked"
    if is_login_page(soup) or (title.startswith("sahibinden.com giriş")):
        return "login"
    if any(h in low for h in EMPTY_HINTS) or soup.select_one(SELECTORS["result_table"]):
        return "empty"
    return "unknown"


# --------------------------------------------------------------------------- #
# Arama sonuç sayfası
# --------------------------------------------------------------------------- #


@dataclass
class SearchRow:
    source_id: str
    url: str
    title: str
    price: int | None
    year: int | None = None
    km: int | None = None
    trim: str = ""          # Tablodaki "Model" sütunu, ör. "1.4 Fire Urban"
    color: str = ""
    city: str = ""
    listed_at: date | None = None


def _header_names(soup: BeautifulSoup) -> list[str]:
    return [_text(c).casefold() for c in soup.select(SELECTORS["result_header_cells"])]


def parse_search_page(html: str) -> list[SearchRow]:
    soup = BeautifulSoup(html, "html.parser")
    headers = _header_names(soup)
    rows = []
    for tr in soup.select(SELECTORS["result_rows"]):
        link = tr.select_one(SELECTORS["row_title_link"])
        href = link.get("href", "") if link else ""
        row = SearchRow(
            source_id=str(tr.get("data-id")),
            url=href if href.startswith("http") else BASE_URL + href,
            title=_text(link),
            price=parse_number(_text(tr.select_one(SELECTORS["row_price"]))),
            listed_at=parse_tr_date(_text(tr.select_one(SELECTORS["row_date"]))),
            city=_text(tr.select_one(SELECTORS["row_location"])).split(" ")[0],
        )
        cells = tr.find_all("td", recursive=False)
        if headers and len(headers) == len(cells):
            for name, cell in zip(headers, cells):
                value = _text(cell)
                if name == "yıl":
                    row.year = parse_number(value)
                elif name == "km":
                    row.km = parse_number(value)
                elif name == "renk":
                    row.color = value
                elif name == "model":
                    row.trim = value
        else:
            _guess_attributes(row, tr)
        rows.append(row)
    return rows


def _guess_attributes(row: SearchRow, tr: Tag) -> None:
    """Başlık satırı eşleşmezse yıl/km'yi değer biçiminden tahmin eder."""
    for cell in tr.select("td.searchResultsAttributeValue"):
        value = _text(cell)
        if re.fullmatch(r"(19|20)\d{2}", value) and row.year is None:
            row.year = int(value)
        elif re.fullmatch(r"[\d.]+", value) and row.km is None:
            row.km = parse_number(value)
        elif value and not row.color and not re.search(r"\d", value):
            row.color = value
    tag = tr.select_one("td.searchResultsTagAttributeValue")
    if tag and not row.trim:
        row.trim = _text(tag)


# --------------------------------------------------------------------------- #
# İlan detay sayfası
# --------------------------------------------------------------------------- #


@dataclass
class Detail:
    info: dict[str, str] = field(default_factory=dict)   # "Yakıt Tipi" -> "Benzin" ...
    price: int | None = None
    description: str = ""
    painted_parts: int = 0
    replaced_parts: int = 0
    tramer_tl: float = 0.0
    heavy_damage: bool = False
    damage_source: str = "yok"      # bolum / aciklama / yok


_PART_SECTION_RE = {
    "painted": re.compile(r"(lokal\s+)?boyal[ıi]\s+par[çc]alar", re.I),
    "replaced": re.compile(r"de[ğg]i[şs](en|mi[şs])\s+par[çc]alar", re.I),
}
_TRAMER_RE = re.compile(r"tramer[^\d]{0,25}?(\d[\d.]*(?:,\d+)?)\s*(bin|b|tl|₺)?", re.I)
_CLEAN_RE = re.compile(r"\b(hatas[ıi]z|boyas[ıi]z|de[ğg]i[şs]ensiz|tramersiz)\b", re.I)


def _count_parts_from_sections(soup: BeautifulSoup) -> tuple[int | None, int | None]:
    """'Boyalı Parçalar' / 'Değişen Parçalar' başlıklarının altındaki maddeleri sayar."""
    counts: dict[str, int | None] = {"painted": None, "replaced": None}
    for kind, rx in _PART_SECTION_RE.items():
        total = None
        for node in soup.find_all(string=rx):
            parent = node.find_parent(["div", "section", "li", "dt", "h3", "h4", "strong", "span"])
            lst = parent.find_next("ul") if parent else None
            if lst is None:
                continue
            items = [li for li in lst.find_all("li") if _text(li)]
            total = (total or 0) + len(items)
        counts[kind] = total
    return counts["painted"], counts["replaced"]


def _count_parts_from_diagram(soup: BeautifulSoup) -> dict[str, int] | None:
    """İlan sayfasındaki araç parça diyagramından boya/değişen sayısı."""
    parts = soup.select(SELECTORS["damage_parts"])
    if not parts:
        return None
    counts = {"painted": 0, "local": 0, "replaced": 0, "original": 0}
    for part in parts:
        for cls in part.get("class") or []:
            if cls in DAMAGE_CLASSES:
                counts[DAMAGE_CLASSES[cls]] += 1
                break
    return counts


def _parse_tramer(text: str) -> float:
    m = _TRAMER_RE.search(text)
    if not m:
        return 0.0
    try:
        num = float(m.group(1).replace(".", "").replace(",", "."))
    except ValueError:
        return 0.0
    if (m.group(2) or "").casefold() in ("bin", "b") or num < 1000:
        num *= 1000      # "tramer 12 bin" ya da "tramer 12"
    return num


def parse_detail_page(html: str) -> Detail:
    soup = BeautifulSoup(html, "html.parser")
    d = Detail()
    for item in soup.select(SELECTORS["detail_info_items"]):
        label_el = item.find("dt") or item.find("strong")
        value_el = item.find("dd") or item.find("span")
        label = _text(label_el)
        value = _text(value_el) if value_el else _text(item).replace(label, "", 1).strip()
        if label and label not in d.info:
            d.info[label] = value
    d.price = parse_number(_text(soup.select_one(SELECTORS["detail_price"]))) or None
    d.description = mask_phones(_text(soup.select_one(SELECTORS["detail_description"])))

    hv = d.info.get("Ağır Hasar Kayıtlı", "").casefold()
    d.heavy_damage = hv.startswith("evet")

    diagram = _count_parts_from_diagram(soup)
    painted, replaced = _count_parts_from_sections(soup)
    if diagram is not None:
        # Lokal boya da boyalı sayılır (ihtiyatlı: değeri düşük tahmin etmek
        # yanlış "fırsat" alarmından iyidir)
        d.painted_parts = diagram["painted"] + diagram["local"]
        d.replaced_parts = diagram["replaced"]
        d.damage_source = "diyagram"
    elif painted is not None or replaced is not None:
        d.painted_parts, d.replaced_parts = painted or 0, replaced or 0
        d.damage_source = "bolum"
    else:
        desc = d.description.casefold()
        m_p = re.search(r"(\d+)\s*(adet\s*)?(parça\s*)?(lokal\s*)?boya", desc)
        m_r = re.search(r"(\d+)\s*(adet\s*)?(parça\s*)?de[ğg]i[şs]en", desc)
        if m_p or m_r:
            d.painted_parts = int(m_p.group(1)) if m_p else 0
            d.replaced_parts = int(m_r.group(1)) if m_r else 0
            d.damage_source = "aciklama"
        elif _CLEAN_RE.search(desc):
            d.damage_source = "aciklama"
    d.tramer_tl = _parse_tramer(d.description)
    return d
