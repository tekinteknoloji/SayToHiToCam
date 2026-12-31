# SayToHiToCam — Kurulum ve kullanım kılavuzu

SayToHiToCam, bilgisayara bağlı USB/dahili kamerayı veya bir ağ kamerasını kullanarak canlı görüntü, yüz tanıma ve Türkçe sesli karşılama sunar. Ana kameraya ek olarak ikinci kamera izlenebilir. Panel şifresizdir ve yerel ağdaki cihazlardan kullanılabilir.

**[TT Lisans 1.0](LICENSE)** kişisel, ticari olmayan kullanıma ücretsiz izin verir. İşletme içi kullanım dahil ticari kullanım için önceden yazılı, ücretli lisans gerekir.

> **Başlamadan önce** — Panel şifresizdir. Ağdaki erişimi olan cihazlar görüntüyü izleyebilir ve kayıtları yönetebilir. Yalnızca güvenilir ağlarda çalıştırın. Kişi kaydı öncesinde izin alın. Yüz karşılaştırması yerelde yapılır. Yeni bir ses üretilirken ad ve hitap dahil karşılama metni edge-tts ile Microsoft’un çevrimiçi ses hizmetine gönderilir.

## 1. Gereksinimler

- Windows bilgisayar, çalışan kamera sürücüsü ve tarayıcı.
- 64 bit Python. Bu sürüm Windows üzerinde Python **3.15.2** ile test edilmiştir; başka sürümlerdeki paket uyumluluğu ayrıca doğrulanmalıdır.
- İlk kurulumda paketler ve modeller için internet bağlantısı.
- Yeni karşılama sesi oluşturulurken internet bağlantısı. Mevcut sesler yerelden çalınır.
- Yerel hoparlörden ses için Windows Media Player COM bileşeni; tarayıcı sesi için tarayıcının ses çalmaya izin vermesi gerekir.

## 2. GitHub'dan indirme

Depoda **Code → Download ZIP** seçin ve ZIP'i yazma izniniz olan bir klasöre çıkarın. Uygulamayı ZIP'in içinden çalıştırmayın.

Git kullanıyorsanız:

```powershell
git clone https://github.com/tekinteknoloji/SayToHiToCam.git
cd SayToHiToCam
```

Dağıtımda kayıtlı kişi, yüz fotoğrafı/vektörü, karşılama sesi, kamera parolası veya video bulunmaz. İlk kurulum boş başlar. Genel amaçlı YuNet ve SFace modelleri kurulum sırasında resmi OpenCV deposundan indirilir; bunlar bu uygulamada kaydedilmiş kişilere ait veriler değildir.

## 3. İlk kurulum

1. Python kurulu değilse [resmi Python Windows indirme sayfasından](https://www.python.org/downloads/windows/) kurun. Kurulumda Python'u PATH'e ekleyin.
2. `kurulum.bat` dosyasını çift tıklayın.
3. Betik `.venv` oluşturur, `requirements.txt` paketlerini kurar ve iki modeli indirir. Her modelin SHA-256 özeti doğrulanır. Mevcut kişi ve kamera verilerine dokunulmaz.
4. **Kurulum tamamlandı** mesajını bekleyin.

Elle kurulum alternatifi:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe modelleri_indir.py
```

Modellerin sabitlenmiş kaynak sürümü ve doğrulama özetleri `modelleri_indir.py` içindedir. Kaynak/lisans bağlantıları [THIRD_PARTY.md](THIRD_PARTY.md) dosyasındadır.

## 4. Başlatma ve kapatma

1. `baslat.bat` dosyasına çift tıklayın.
2. Sunucu hazır olduğunda tarayıcı otomatik açılır: **http://localhost:5050**.
3. Şifre veya erişim anahtarı girilmez. Terminal penceresini açık tutun.
4. Kapatırken önce panelde sürmekte olan video kaydını durdurun. Ardından terminalde `Ctrl+C` kullanın; BAT'ın bekleme ekranını kapatın.

Alternatif: `.\.venv\Scripts\python.exe dashboard.py` veya PowerShell'den `.\baslat.ps1`.

## 5. Kamera ekleme

Temiz kurulumda kamera seçili değildir. Sağdaki **Kamera seçimi → Kamera ekle** bölümünü açın.

| Tür | Girilecek bilgi | Kullanım |
| --- | --- | --- |
| Dahili kamera | Cihaz numarası; önce `0` deneyin | Dizüstü bilgisayarın kamerası |
| USB kamera | Cihaz numarası; `0`, `1`, `2`… | Bilgisayara bağlı harici kamera |
| IP / Ağ kamerası | Tam RTSP veya HTTP akış adresi | Yerel ağdaki kamera |

Kameraya ayırt edilebilir bir ad verin, **Kaydet** düğmesine basın. Ardından listeden seçip **Seçilen kameraya bağlan** düğmesini kullanın. Görüntü gelince durum **CANLI YAYIN** olur.

USB ve dahili kameralar aynı numaralandırmayı kullanır; tür seçimi tek başına cihazı keşfetmez. **Yerel kameraları bul** ile Windows listesinden seçebilirsiniz. Kamera başka uygulamada açıksa o uygulamayı kapatın. Windows kamera gizlilik ayarlarında masaüstü uygulamalarına izin verin.

IP kamera için örnek biçim: `rtsp://kullanici:parola@KAMERA-IP:554/akis-yolu`. Gerçek yol üreticiye göre değişir. Kamera yönetim sayfasının adresi görüntü akışı olmayabilir. IP kamera yoksa bu türü eklemeyin.

Seçim `cameras.local.json` dosyasında korunur. Kamera değiştirildiğinde eski kareler/takip temizlenir ve sürmekte olan video kaydı kapanır. Panelin açılması tek başına kameranın bağlandığını göstermez.

## 6. Yerel ağdaki telefon veya diğer bilgisayardan erişim

1. Sunucu bilgisayarda `ag_izni.bat` dosyasına sağ tıklayıp **Yönetici olarak çalıştır** seçin. Bu işlem yerel alt ağdan TCP 5050 erişimi için Windows güvenlik duvarı kuralı ekler.
2. Sunucu bilgisayar ve diğer cihaz aynı yerel ağda olmalıdır. Misafir Wi-Fi veya cihaz izolasyonu bağlantıyı engelleyebilir.
3. Sunucuda `ipconfig` çalıştırın; kullanılan Wi-Fi/Ethernet bağdaştırıcısının IPv4 adresini bulun. Sanal makine bağdaştırıcısının adresini kullanmayın.
4. Diğer cihazda `http://SUNUCU-IP:5050` açın. Örneğin sunucu adresiniz `192.168.0.50` ise `http://192.168.0.50:5050` kullanın.

Telefonun `localhost` adresi telefona aittir; sunucuya bağlanmak için sunucunun IP adresini yazmalısınız. Sunucu IP'si değişebilir. Uygulama özel IPv4 adreslerini ve localhost'u kabul eder, CSRF kontrolü yapar. IPv6 yerel ağ erişimi bu sürümde yapılandırılmamıştır.

**Şifresiz kullanımın kapsamı:** Erişebilen yerel ağ cihazları canlı görüntüyü görebilir, kişileri yönetebilir ve kayıt başlatabilir. Bu davranış bu sürümün tercihidir. İnternet için yönlendiricide port yönlendirmesi açılmamalıdır.

## 7. Kişi kaydı ve karşılama

1. **Yüz Tanıma & Selamlama** modunu seçin.
2. Kayıt edilecek kişi kameraya baksın. Birden fazla yüz varsa **Kadrajdaki Yüzler** bölümünden doğru yüzü seçin.
3. Kişi adını ve hitap seçimini girin. Ad alanı harf, boşluk ve tire kabul eder.
4. **Tek Açı Çek** ile bir örnek veya **3 Açı Otomatik Çek** ile yönlendirmeli üç örnek kaydedin.
5. Mevcut kişiye **Açı Ekle** ile örnek ekleyebilirsiniz. **Dinle** karşılama sesini dener, **Sıfırla** ziyaret oturumunu sıfırlar.

Yeni ses oluşturulamazsa kayıt başarılı sayılmaz; internet bağlantısını kontrol edip yeniden deneyin. Yüz benzerlik skorları kesin kimlik doğruluğu yüzdesi değildir. İyi ışık ve farklı açılardan temiz örnekler önemlidir.

Kişi tanınınca ziyaret oturumu boyunca bir kez karşılanır; kesintisiz yaklaşık 20 dakika görülmezse sonraki gelişte yeniden karşılanabilir. Uygulama yeniden başlatıldığında bellekteki ziyaret oturumları sıfırlanır. Sunucu bilgisayarda localhost veya kendi ağ adresiyle açılan panelde otomatik sesi Windows oynatıcısı verir. Başka cihazlarda tarayıcı da selamlamayı çalabilir. Tarayıcı izinleri otomatik oynatmayı engelleyebilir.

## 8. İzleme, fotoğraf ve video

- **Normal:** Canlı izleme.
- **Hareket:** Hareket algılama ve olay günlüğü.
- **Fotoğraf Çek:** `snapshots/` içine anlık görüntü.
- **Kayıt:** `recordings/` içine MP4; aynı düğme ile durdurulur.

Kamera bağlantısı yoksa önce bağlantıyı düzeltin. Kayıtları uygulama kapanmadan önce durdurun. Kullanılan disk alanını takip edin.

## 9. Yedekleme ve gizlilik

**bakim.bat** menüsünde panel kapalıyken 1 ile kişi veritabanını, yüz klasörünü ve selamlama seslerini yerel olarak yedekleyin. 2 ile tarihli yedeği seçip ONAY yazın. Dosya özetleri kontrol edilir ve değişimden önce mevcut veriler ayrıca saklanır. Yalnız kendi güvenilir yedeklerinizi kullanın. backups klasörü şifrelenmez. Kamera ayarları, video ve anlık görüntüleri ayrıca saklayın.

3 ile Windows kullanıcı oturumu açıldığında paneli ve kamerayı başlatan kısayolu ekleyin. 4 ile kaldırın. Varsayılan kapalıdır.

İkinci görüntü için listeden başka bir kayıt seçip **İkinci görüntüyü aç / kapat** düğmesine basın. Bu düğme ana kamerayı değiştirmez. Tanıma, kayıt ve hareket algılama ana kamerada kalır. Ek akış tüm izleyiciler arasında paylaşılır ve son istekten yaklaşık 8 saniye sonra kapanır.


Uygulamayı kapatıp aşağıdakileri birlikte yedekleyin:

| Dosya/klasör | İçerik |
| --- | --- |
| `known_faces.json` | Kişi bilgileri ve yüz özellik vektörleri |
| `known_faces/` | Kayıt sırasında alınan yüz görselleri |
| `greetings_audio/` | Karşılama sesleri |
| `cameras.local.json` | Kamera ayarları ve girilmişse bağlantı parolası |
| `snapshots/`, `recordings/` | İsteğe bağlı fotoğraf ve video arşivi |

Geri yüklerken uygulama kapalı olsun; bu dosyaları aynı konumlarına kopyalayın. Panelde kişi silmek JSON kaydını kaldırır, o kişiye ait eski yüz/ses dosyalarını diskten otomatik silmez.

Bu veriler `.gitignore` ile Git dışında tutulur. Yedekler, günlükler, proje hafızası ve eski prototip betikleri de yayın kapsamı dışındadır. `git add -f` kullanarak kişisel verileri zorla eklemeyin. Bu depo temiz, izin verilen dosya listesiyle yayımlanmıştır.

## 10. Sorun giderme

| Belirti | Yapılacak işlem |
| --- | --- |
| Python bulunamadı | Python kurulumunu/PATH seçimini kontrol edip terminali yeniden açın. |
| `.venv` bulunamadı veya paket eksik | `kurulum.bat` çalıştırın; sistem Python'u yerine proje ortamını kullanın. |
| Model dosyası bulunamadı | `.venv\Scripts\python.exe modelleri_indir.py` çalıştırın. |
| Model özeti farklı | Betik dosyayı değiştirmez. Dosyanın kaynağını kontrol edip güvenilir kopyayı yeniden indirin. |
| `Stream timeout` | Seçili IP kamera erişilemiyor veya akış vermiyor. IP kamera yoksa dahili/USB kamerayı seçin. |
| Dahili kamera siyah | Cihaz numarasını, Windows kamera izinlerini ve kamerayı kullanan diğer uygulamaları kontrol edin. |
| Yerel panel açılıyor, telefon açmıyor | `ag_izni.bat` yönetici izni, sunucu IP'si, aynı ağ ve misafir ağ izolasyonunu kontrol edin. |
| 5050 portu kullanımda | Önceden açılmış uygulamayı kapatın; aynı programı iki kez başlatmayın. |
| Oturum doğrulanamadı | Sayfayı yenileyin; özellikle sunucu yeniden başladıysa eski sekmenin oturumu değişmiştir. |
| Ses yok | İlk kayıt için interneti, ses düzeyini ve tarayıcının ses iznini kontrol edin; **Dinle** ile deneyin. |
| Veritabanı okunamadı | Uygulamayı kapatıp doğrulanmış yedekten geri yükleyin; bozuk dosya üzerine yeni kayıt yazılması engellenir. |

## 11. Testler ve doğrulama sınırları

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe -m pip check
```

Testler yerel ağ erişim politikası, CSRF, kamera ekleme/seçme, kare tazeliği, koordinatlar, atomik yazım, hata davranışları ve model yüklemeyi kapsar. Test verileri yapaydır. JavaScript sözdizimi kontrolü için Node.js varsa kullanılır.

Geliştirme bilgisayarında dahili kameranın cihaz 0 üzerinden kare verdiği doğrulandı. Bu, başka bilgisayarlarda aynı cihaz numarasının geçerli olduğu veya gerçek kişi tanıma/ses kabulünün tamamlandığı anlamına gelmez. Başka fiziksel cihazdan yerel ağ erişimi ve hoparlör kabulü ayrıca denenmelidir.

## 12. Yerel yanlış eşleşme testi

Panelden bağımsız olarak proje klasöründe PowerShell ile çalıştırın.

```powershell
.\.venv\Scripts\python.exe yanlis_eslesme.py "D:\Test\KayitsizKisiler"
```

Klasöre yalnızca kayıtlı olmayan kişilerin izinli ve tek yüzlü görüntülerini koyun. Araç hiçbir görüntüyü kaydetmez veya yüklemez. Bir fotoğraftaki eşleşmeyi ölçer, üç karelik selamlama kararını ölçmez. Sıfır veya birden fazla yüz içeren görüntüler ayrı sayılır.
