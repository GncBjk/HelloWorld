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
| `CsvCollector` | Elle derlenen veri ve testler için. |
| sahibinden.com (`firsat collect`) | Hazır. Seçiciler canlı sitede henüz doğrulanmadı; ilk çalıştırmada aşağıdaki kontrolü yapın. |

`data/` altındaki örnek veriler Aralık 2026'da web aramasıyla derlendi.
İlanların hâlâ yayında olduğu doğrulanmadı. Tarihi bilinmeyen ilanlara yaklaşık
bir tarih (2026-11-01) verildi.

### sahibinden.com toplayıcısı

**Kendi bilgisayarınızda** çalışır, bulut sunucudan çalışmaz (site veri merkezi
IP'lerini engelliyor). Davranışı:

- **Gerçek tarayıcı:** Görünür bir Chromium penceresi açar, profil
  `~/.firsat/tarayici` klasöründe kalır.
- **İnsan hızı:** Sayfalar arasında 8–20 sn bekler. Günde en fazla 300 sayfa
  açar (arama ve detay sayfaları birlikte). Tüm ayarlar `aramalar.toml` içinde.
- **Doğrulama sayfası:** Bot hiçbir şeye tıklamaz, atlatmaya çalışmaz.
  15 sn arayla iki kez sayfanın kendiliğinden geçip geçmediğine bakar; geçerse
  devam eder. Geçmezse bildirim (Telegram) gönderir, 6 saat siteye hiç istek
  atmaz ve durur. Etkileşimli modda isterseniz pencerede kendiniz çözüp devam
  ettirebilirsiniz.
- **Kişisel veri:** Satıcı adı ve telefon okunmaz, açıklamadaki telefonlar
  maskelenir.
- **Detay okunmamış ilanlar** (hasar bilgisi bilinmeyenler) fırsat olarak
  bildirilmez.

İki tarama modu var:

| Mod | Ne yapar? | Ne zaman? |
|---|---|---|
| `--mode full` | Fiyat aralığını bantlara bölüp tüm ilanları gezer. Bütçe biterse ertesi gün kaldığı yerden devam eder. Döngü bitince, döngü boyunca hiç görülmeyen ilanları "kalktı" işaretler. | İlk kurulumda, sonra haftada bir |
| `--mode incremental` | En yeni ilanların ilk sayfalarına bakar. Sayfadaki her ilan zaten biliniyorsa durur. | Her gün |

**İlk kurulum:**

```bash
pip install -e ".[dev,toplayici]"
playwright install chromium

# 0) sahibinden.com arama sonuçları için giriş istiyor. Botun tarayıcısında
#    kendi hesabınızla bir kez giriş yapın (oturum ~/.firsat/tarayici'da kalır):
firsat login

# 1) Seçici kontrolü: sahibinden.com'da bir Egea arama sayfasını ve bir ilan
#    sayfasını tarayıcıdan "Farklı kaydet" (yalnızca HTML) ile kaydedin, sonra:
firsat parse-html egea_arama.html
firsat parse-html egea_ilan.html
#    Yıl, km, fiyat, model ve hasar alanları doluysa hazırsınız. Boş geliyorsa
#    HTML'yi paylaşın; firsat/collectors/sahibinden_parse.py içindeki SELECTORS
#    güncellenir.

# 2) Önce tek modelle deneyin
firsat --db firsat.db collect --mode full --only egea

# 3) Hepsi (birkaç güne yayılabilir; bütçe dolunca ertesi gün devam eder)
firsat --db firsat.db collect --mode full
```

**Zamanlama:**

```bash
# Linux/macOS (crontab -e). Her gün 10:17'de artımlı tarama, pazar günü tam tarama,
# ardından referans hesabı ve bildirim:
17 10 * * 1-6 cd ~/HelloWorld && firsat --db firsat.db collect --unattended --then-scan
17 10 * * 0   cd ~/HelloWorld && firsat --db firsat.db collect --mode full --unattended --then-scan
```

Windows'ta aynı komutlar Görev Zamanlayıcı ile çalıştırılabilir.

**Bilinen sınırlar:**
- Sıfır fiyat listesi olmayan modellerde eski ilanlar endekslenmez; zaman
  ağırlığı (yarılanma süresi 60 gün) bu etkiyi azaltır.
- Model anahtarı marka, seri ve paketten oluşur (ör. `fiat|egea|1.4 fire urban`).
  Vites tipi ayrıca hesaba katılmıyor.

## Yol haritası

1. Seçicileri canlı sayfalarla doğrulamak ve gerçek HTML'yi test örneği olarak eklemek
2. İlan açıklamalarından boya, değişen ve tramer bilgisini LLM ile çıkarma
3. Hasar ve donanım katsayılarını veriden öğrenme (robust regresyon), sonra LightGBM
4. Kalkan ilanlardan satış süresi ve pazarlık payı tahmini
5. Vites tipini değerleme modeline eklemek
