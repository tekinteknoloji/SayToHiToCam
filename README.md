# SayToHiToCam

Windows için canlı kamera, yüz tanıma ve Türkçe sesli karşılama uygulaması. Dahili, USB ve IP kameralar arasından seçim yapılabilir. Panel yerel ağda şifresiz çalışır; aynı anda bir kamera aktiftir.

## Hızlı başlangıç

1. Depoyu indirin ve ZIP içeriğini bir klasöre çıkarın.
2. 64 bit Python kurun; bu sürüm Python 3.15.2 ile test edilmiştir.
3. `kurulum.bat` çalıştırın. Paketler ve resmi OpenCV modelleri indirilir.
4. `baslat.bat` çalıştırın. Tarayıcıda http://localhost:5050 otomatik açılır.
5. **Kamera ekle → Dahili kamera → Cihaz numarası 0 → Kaydet → Seçilen kameraya bağlan** akışını kullanın. Cihaz numarası bilgisayara göre değişebilir.

**[Kurulum ve kullanım kılavuzu](KURULUM-VE-KULLANIM.md)**: kamera türleri, kişi kaydı, ses, video, yedekleme ve sorun giderme.

## Yerel ağ erişimi

`ag_izni.bat` dosyasını bir kez yönetici olarak çalıştırın. Aynı ağdaki cihazda `http://SUNUCU-IP:5050` açın. Sunucu IP'sini `ipconfig` ile öğrenin. Panelde şifre yoktur; erişebilen yerel ağ kullanıcıları görüntüyü görebilir ve yönetim işlemleri yapabilir. İnternete port yönlendirmesi için tasarlanmamıştır.

## Yayın içeriği

Bu depo kişi veritabanı, yüz görselleri/vektörleri, karşılama sesleri, kamera parolaları, fotoğraf/video kayıtları, yedekler veya proje hafızası içermez. Temiz kurulum boş başlar. Genel amaçlı ONNX modelleri resmi kaynaktan doğrulanarak indirilir; [kaynak bilgileri](THIRD_PARTY.md).

## Geliştirme

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
.\.venv\Scripts\python.exe -m pip check
```

Uygulama giriş noktası `dashboard.py`, yüz motoru `face_engine.py`, yapılandırma ve atomik yazım yardımcıları `app_support.py` dosyalarıdır. Testler gerçek kişi verisi kullanmaz. Donanım, gerçek kişi tanıma ve hoparlör kabulü ayrıca yapılmalıdır.
