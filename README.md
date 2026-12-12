# Fırsat — ikinci el araç fırsat botu

İkinci el araç ilanlarını **kendi veritabanındaki referansla** değerler. Piyasa
değerinin belirgin altında kalan ilanları "fırsat", aşırı ucuz olanları
"şüpheli" olarak bildirir.

## Nasıl çalışır?

```
[Toplayıcı] --> [Veritabanı: ilanlar + fiyat geçmişi] --> [Referans tablosu (her gece)] --> [Değerleme] --> [Bildirim]
```

- Siteye sadece **veri toplamak** için gidilir. Değerleme her zaman yerel
  veritabanından yapılır.
- Kalkan ilanlar silinmez, `removed` olarak işaretlenir. Bu kayıtlar ileride
  satış süresi ve pazarlık payını ölçmek için kullanılacak.

## Değerleme matematiği

Fiyat log ölçeğinde modellenir (hedonik fiyat modeli):

```
ln(Fiyat) = θ[model, yıl] − β · (km − km_ref) / 10.000 + ln(f_hasar) + ln(f_donanım) + hata
```

| Bileşen | Nasıl bulunur? |
|---|---|
| θ (taban fiyat) | Aynı model ve yıldaki ilanların ağırlıklı medyanı. Yeni ilanlar daha ağır basar (yarılanma süresi 60 gün). |
| Endeksleme | Eski ilan fiyatları, sıfır fiyat listesindeki değişim oranıyla bugüne taşınır. |
| β (km katsayısı) | Grup içinden Theil–Sen ile öğrenilir. Grup yetersizse modelin tüm yılları birlikte kullanılır, o da yetmezse 0,02 alınır. |
| f_hasar | Boyalı parça başına %1, değişen parça başına %3, tramer oranı, ağır hasarda ×0,70. **Başlangıç değerleri**; veri biriktikçe veriden öğrenilecek. |
| σ (tipik hata) | Ağırlıklı MAD ile hesaplanır. Referans hesabında \|z\| > 3 olan ilanlar dışlanır. |

Fırsat kararı: `z = ln(ilan / tahmin) / σ`

| z | Etiket |
|---|---|
| z ≤ −3 | `supheli`: aşırı ucuz; dolandırıcılık veya gizli hasar ihtimali |
| −3 < z ≤ −1,5 | `firsat` |
| z ≥ 1,5 | `pahali` |
| arası | `normal` |

Her değerleme üç fiyat verir:
- **İlan değeri**
- **Gerçekçi satış:** pazarlık sonrası, %4 düşük
- **Galeri alım:** gerçekçi satıştan %10 düşük

Tüm katsayılar `firsat/config.py` içinde.

## Kurulum ve kullanım

```bash
pip install -e ".[dev]"

firsat --db firsat.db import-csv data/ornek_x1_ilanlar.csv
firsat --db firsat.db import-new-prices data/ornek_sifir_fiyatlar.csv
firsat --db firsat.db build-reference --as-of 2026-12-12

# Tek bir aracı değerle
firsat --db firsat.db value --brand BMW --model X1 --trim "xDrive25e M Sport" \
    --year 2025 --km 25000 --features "panoramik cam tavan"

# Aktif ilanları tara, fırsatları bildir (aynı ilan + aynı fiyat bir kez bildirilir)
firsat --db firsat.db scan

pytest
```

Telegram bildirimi için `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` ortam
değişkenlerini ayarlayın. Ayarlanmazsa bildirimler konsola yazılır.

## Veri toplama

| Toplayıcı | Durum |
|---|---|
| `CsvCollector` | Hazır. Elle derlenen veri ve testler için. |
| `SahibindenCollector` | **Henüz yazılmadı.** Sitenin kullanım koşulları otomatik erişimi kısıtlıyor ve site veri merkezi IP'lerini engelliyor. Plan: kullanıcının kendi bilgisayarında, düşük hızda, seçili modellerle sınırlı tarama ve sitenin "Aramayı Kaydet" bildirimleri. Kişisel veri (isim, telefon) saklanmayacak. |

`data/` altındaki örnek veriler Aralık 2026'da web aramasıyla derlendi.
İlanların hâlâ yayında olduğu doğrulanmadı. Tarihi bilinmeyen ilanlara yaklaşık
bir tarih (2026-11-01) verildi.

## Yol haritası

1. sahibinden.com toplayıcısı (ilk tam tarama, ardından günlük artımlı tarama)
2. İlan açıklamalarından boya, değişen ve tramer bilgisini LLM ile çıkarma
3. Hasar ve donanım katsayılarını veriden öğrenme (robust regresyon), sonra LightGBM
4. Kalkan ilanlardan satış süresi ve pazarlık payı tahmini
5. Zamanlanmış çalışma (günlük tarama → referans hesabı → tarama ve bildirim)
