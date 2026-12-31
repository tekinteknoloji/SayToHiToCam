# Üçüncü taraf bileşenleri

Python paketleri `requirements.txt` içinde listelenir; kendi lisanslarına tabidir.

Yüz algılama ve özellik çıkarma modelleri GitHub yayınına ikili olarak dahil edilmez. `modelleri_indir.py`, aşağıdaki resmi OpenCV Zoo kaynaklarından sabit sürümü indirir ve SHA-256 doğrular:

- [YuNet model ve lisans dosyası](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet): `face_detection_yunet_2023mar.onnx`.
- [SFace model ve lisans dosyası](https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_recognition_sface): `face_recognition_sface_2021dec.onnx`.

Bu genel modeller bu uygulamada kaydedilen kişi bilgilerini içermez. Uygulamanın ürettiği kişisel yüz vektörleri ayrı `known_faces.json` dosyasında tutulur ve depoya gönderilmez.

Yerel kamera listesi için cv2-enumerate-cameras, Türkçe ses üretimi için edge-tts kullanılır. Ses üretiminde çevrimiçi hizmetin kendi koşulları geçerlidir.
