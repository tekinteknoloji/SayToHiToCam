# SayToHiToCam

SayToHiToCam, Windows bilgisayarınızı Türkçe sesli karşılama yapan bir kamera paneline dönüştürür. Tarayıcıda canlı görüntüyü açın, izin veren bir kişiyi birkaç açıdan kaydedin ve tanındığında adıyla karşılayın.

**[Kurulum ve kullanım kılavuzu](KURULUM-VE-KULLANIM.md)** · [ZIP indir](https://github.com/tekinteknoloji/SayToHiToCam/archive/refs/heads/main.zip) · [TT Lisans 1.0](LICENSE)

## Nasıl çalışır?

1. Dahili, USB veya IP kameradan gelen görüntü bilgisayarda işlenir. OpenCV YuNet yüzleri bulur, SFace her yüz için sayısal bir temsil üretir.
2. Uygulama bu temsili yerel kayıtlarla karşılaştırır. Bir kişi üç ardışık karede tanınırsa kayıtlı karşılama sesi çalar.
3. Aynı kişi görüntüde kaldığı sürece tekrar selamlanmaz. Kesintisiz 20 dakika görülmezse sonraki gelişinde yeniden karşılanabilir. Uygulama kapanınca ziyaret oturumları sıfırlanır.

Ana kamerada normal görüntü, hareket algılama ve yüz tanıma modları bulunur. Fotoğraf çekebilir, video kaydedebilir ve ikinci bir kamerayı aynı anda izleyebilirsiniz. İkinci görüntü yalnızca izleme amaçlıdır.

## İlk çalıştırma

- Windows, 64 bit Python, kamera ve hoparlör gerekir. Geliştirme ortamında Python 3.15.2 kullanıldı.
- ZIP dosyasını yazılabilir bir klasöre çıkarın. **kurulum.bat** dosyasını çalıştırın. Python paketleri ile doğrulama özeti kontrol edilen iki OpenCV modeli internetten indirilir.
- **baslat.bat** dosyasını açın. Tarayıcıda [yerel panel](http://localhost:5050) açılır. Komut penceresini açık tutun.
- **Kamera ekle → Yerel kameraları bul** yolunu izleyin. Kamerayı seçin, kaydedin ve **Seçilen kameraya bağlan** düğmesine basın.
- **Yüz Tanıma & Selamlama** modunda yüzü seçip adı ve hitabı girin. **Tek Açı Çek** ile kaydedin. **Dinle** ile sesi kontrol edin.

## Veriler ve erişim

**Panel şifresizdir.** Yerel ağdan panele ulaşabilen kişiler görüntüyü izleyebilir, kayıt başlatabilir ve kişileri yönetebilir. Yalnızca güvenilir ağda kullanın. İnternete port açmayın.

Yüz karşılaştırması yerelde yapılır. Yeni ses oluşturulurken ad ve hitap içeren selamlama metni edge-tts üzerinden Microsoft’un çevrimiçi ses hizmetine gönderilir. Mevcut sesler diskten çalınır. Kişilerin iznini alın. Tanıma hatalı sonuç verebilir. Uygulamayı kimlik doğrulama veya kapı kilidi kontrolü için kullanmayın.

**bakim.bat** ile kişi verilerini yedekleyebilir, geri yükleyebilir veya Windows oturumu açıldığında otomatik başlatmayı seçebilirsiniz. İlk kurulumda kişi verisi bulunmaz.

## Lisans

[TT Lisans (Tekin Teknoloji Lisansı) 1.0](LICENSE) kapsamında kişisel, ticari olmayan kullanım ücretsizdir. İşletme içi veya ticari kullanım için önceden yazılı, ücretli lisans gerekir. [Ticari lisans başvurusu](https://github.com/tekinteknoloji/SayToHiToCam/issues/new) açarken kişisel veri, kamera adresi veya parola paylaşmayın.

[Üçüncü taraf bileşenleri](THIRD_PARTY.md) kendi lisanslarına tabidir.
