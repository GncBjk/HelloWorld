"""Kaydedilmiş bir sayfanın yapısını özetler (seçicileri güncellemek için).

Sayfanın tamamını paylaşmak yerine bu özetin paylaşılması yeterlidir. Özet,
fiyat ve ilan bilgisi çevresindeki HTML iskeletini gösterir; telefon numaraları
maskelenir ve metinler kısaltılır.
"""

from __future__ import annotations

import re
from collections import Counter

from bs4 import BeautifulSoup, Comment, Tag

from .sahibinden_parse import BLOCK_HINTS, mask_phones

PRICE_RE = re.compile(r"\d{1,3}(?:\.\d{3})+\s*(?:TL|₺)")


def _path(el: Tag, depth: int = 7) -> str:
    parts = []
    while el is not None and isinstance(el, Tag) and el.name != "[document]" and depth:
        desc = el.name
        if el.get("id"):
            desc += f"#{el['id']}"
        classes = el.get("class") or []
        if classes:
            desc += "." + ".".join(classes[:3])
        data = [a for a in el.attrs if a.startswith("data-")][:3]
        if data:
            desc += "[" + ",".join(data) + "]"
        parts.append(desc)
        el = el.parent
        depth -= 1
    return " > ".join(reversed(parts))


def _skeleton(el: Tag, max_chars: int = 2500) -> str:
    """Metinleri kısaltılmış, script/style'ı çıkarılmış HTML iskeleti."""
    el = BeautifulSoup(str(el), "html.parser")
    for bad in el(["script", "style", "svg", "img", "noscript"]):
        bad.decompose()
    for c in el.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    for t in el.find_all(string=True):
        txt = mask_phones(t.strip())
        if len(txt) > 40:
            txt = txt[:40] + "…"
        t.replace_with(txt)
    out = re.sub(r"\s+", " ", str(el))
    out = re.sub(r' (href|src|style)="[^"]*"', "", out)
    return out[:max_chars] + (" …[kısaltıldı]" if len(out) > max_chars else "")


def inspect(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    lines: list[str] = []
    add = lines.append
    title = soup.title.get_text(strip=True) if soup.title else ""
    text = soup.get_text(" ", strip=True)
    add(f"Başlık: {title[:100]}")
    add(f"HTML boyutu: {len(html):,} karakter, görünen metin: {len(text):,} karakter")
    hints = [h for h in BLOCK_HINTS if h in text.casefold() or h in title.casefold()]
    add(f"Engel ipuçları: {hints or 'yok'}")

    scripts = soup.find_all("script")
    big = sorted(((len(s.get_text()), s.get("id") or s.get("type") or "-") for s in scripts),
                 reverse=True)[:5]
    add(f"Script sayısı: {len(scripts)}, en büyükleri (uzunluk, id/type): {big}")

    data_attrs = Counter(a for el in soup.find_all(True) for a in el.attrs if a.startswith("data-"))
    add(f"En sık data-* öznitelikleri: {data_attrs.most_common(12)}")
    classes = Counter(c for el in soup.find_all(True) for c in (el.get("class") or []))
    add(f"En sık class'lar: {classes.most_common(30)}")

    prices = [t for t in soup.find_all(string=PRICE_RE)]
    add(f"\nFiyat görünümlü metin sayısı: {len(prices)}")
    for t in prices[:3]:
        add(f"  '{t.strip()[:30]}'  yol: {_path(t.parent)}")

    # Arama sayfası: ilk fiyatın içinde bulunduğu satır/kart
    if len(prices) >= 3:
        card = prices[0].parent
        for _ in range(8):
            if card.parent is None:
                break
            siblings = [s for s in card.parent.find_all(card.name, recursive=False)]
            if len(siblings) >= 3 and card.get("class") == siblings[1].get("class"):
                break
            card = card.parent
        add(f"\nİlan kartı/satırı adayı: {_path(card)}")
        add("Kart iskeleti:")
        add(_skeleton(card))
        head = card.find_parent("table")
        if head and head.find("thead"):
            add("Tablo başlığı: " + _skeleton(head.find("thead"), 800))

    # Detay sayfası: "İlan No" ve hasar bölümü çevresi
    for label in ("İlan No", "Boyalı", "Değişen", "Tramer"):
        node = soup.find(string=re.compile(label))
        if node is None:
            add(f"\n'{label}' metni bulunamadı")
            continue
        box = node.parent
        for _ in range(3):
            if box.parent is not None and len(box.get_text()) < 300:
                box = box.parent
        add(f"\n'{label}' yolu: {_path(node.parent)}")
        add(_skeleton(box, 1800))
    return "\n".join(lines)
