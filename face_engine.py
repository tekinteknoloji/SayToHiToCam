import os
import hashlib
import copy
import tempfile
import pythoncom
from app_support import atomic_json, valid_name
import cv2
import json
import time
import base64
import asyncio
import threading
import numpy as np
import edge_tts
import win32com.client

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FACES_DIR = os.path.join(BASE_DIR, "known_faces")
AUDIO_DIR = os.path.join(BASE_DIR, "greetings_audio")
DB_PATH = os.path.join(BASE_DIR, "known_faces.json")

os.makedirs(FACES_DIR, exist_ok=True)
os.makedirs(AUDIO_DIR, exist_ok=True)

def compute_box_iou(boxA, boxB):
    """İki kutu arasındaki Intersection over Union (IoU) oranını hesaplar."""
    xA = max(boxA[0], boxB[0])
    yA = max(boxA[1], boxB[1])
    xB = min(boxA[0] + boxA[2], boxB[0] + boxB[2])
    yB = min(boxA[1] + boxA[3], boxB[1] + boxB[3])
    interArea = max(0, xB - xA) * max(0, yB - yA)
    boxAArea = boxA[2] * boxA[3]
    boxBArea = boxB[2] * boxB[3]
    return interArea / float(boxAArea + boxBArea - interArea + 1e-6)

def compute_box_norm_dist(boxA, boxB):
    """İki kutunun merkezleri arasındaki normalize edilmiş mesafeyi hesaplar."""
    cAx = boxA[0] + boxA[2] / 2.0
    cAy = boxA[1] + boxA[3] / 2.0
    cBx = boxB[0] + boxB[2] / 2.0
    cBy = boxB[1] + boxB[3] / 2.0
    dist = ((cAx - cBx) ** 2 + (cAy - cBy) ** 2) ** 0.5
    avg_dim = (boxA[2] + boxA[3] + boxB[2] + boxB[3]) / 4.0
    return dist / (avg_dim + 1e-6)


class FaceGreetingEngine:
    def __init__(self):
        self.lock = threading.Lock()
        self.audio_lock = threading.Lock()
        self.playback_lock = threading.Lock()
        self.audio_state = 'Hazır'
        
        # Load YuNet & SFace models
        yunet_path = os.path.join(BASE_DIR, "face_detection_yunet.onnx")
        sface_path = os.path.join(BASE_DIR, "face_recognition_sface.onnx")
        
        self.detector = cv2.FaceDetectorYN.create(yunet_path, "", (640, 360), 0.6, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create(sface_path, "")
        
        self.database_error = False
        self.known_faces = {}
        
        # Doğruluk eşikleri
        self.MATCH_THRESHOLD = 0.60       # Tanıma için temel eşik (%60)
        self.AMBIGUITY_MARGIN = 0.08      # İki kişi arasındaki güvenlik payı (%8)
        self.CONSECUTIVE_REQUIRED = 3     # Karşılama için gereken ardışık kare sayısı
        self.consecutive_counter = {}     # {name: count}
        
        # %70 ÜSTÜ TANIMA KİLİDİ (Identity Lock)
        # İzleme geçmişi tek başına kimlik kanıtı değildir.
        self.LOCK_THRESHOLD = 0.70
        self.TRACK_MAX_ABSENCE = 6.0      # Kadrajdan çıkmış sayılması için süre (saniye)
        self.next_track_id = 1
        self.active_tracks = {}           # {track_id: dict}
        
        # 20 DAKİKA KESİNTİSİZ YOKLUK KURALI (1200 Saniye)
        # Müşteri kamera açısında durduğu sürece 20 dk geçse de ASLA tekrar selamlamaz.
        # Sadece kamerada 20 dakika boyunca HİÇ görülmezse, yeni gelişte tekrar selamlar.
        self.ABSENCE_RESET_TIME = 20 * 60  # 1200 saniye (20 dk)
        
        self.active_session = {}          # {name: bool} - Kişi şu an mekanda/ziyarette mi?
        self.last_seen_time = {}          # {name: timestamp} - En son kamerada görüldüğü an
        self.last_greeted_time = {}       # {name: timestamp} - En son selamlandığı an
        
        self.latest_greet_event = None
        self.load_database()

    def load_database(self):
        if os.path.exists(DB_PATH):
            try:
                with open(DB_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    for name, info in data.items():
                        features_list = []
                        if "features" in info and isinstance(info["features"], list):
                            for feat in info["features"]:
                                features_list.append(np.array(feat, dtype=np.float32))
                        elif "feature" in info:
                            features_list.append(np.array(info["feature"], dtype=np.float32))
                            
                        info["features"] = features_list
                        self.known_faces[name] = info
                print(f"[FaceEngine] {len(self.known_faces)} adet kayıtlı kişi yüklendi.")
            except Exception as e:
                self.database_error = True
                print("[FaceEngine] Veritabanı okunamadı; üzerine yazma engellendi.")

    def save_database(self):
        if self.database_error:
            raise RuntimeError("Veritabanı okunamadı; kayıt ve silme işlemleri engellendi.")
        data = {}
        for name, info in self.known_faces.items():
            feat_serialized = [f.tolist() for f in info.get("features", [])]
            data[name] = {
                "name": info["name"],
                "gender": info["gender"],
                "title": info["title"],
                "greeting": info["greeting"],
                "audio_file": info["audio_file"],
                "features": feat_serialized,
                "angle_count": len(feat_serialized)
            }
        atomic_json(DB_PATH, data)

    def generate_audio(self, greeting_text, audio_path):
        async def _gen():
            tts = edge_tts.Communicate(greeting_text, "tr-TR-EmelNeural")
            await asyncio.wait_for(tts.save(audio_path), timeout=20)
        try:
            asyncio.run(_gen())
            return True
        except Exception as e:
            print("[FaceEngine] Karşılama sesi üretilemedi.")
            return False

    def play_audio_local(self, audio_path):
        def _play():
            with self.playback_lock:
                pythoncom.CoInitialize()
                self.audio_state = 'Ses hazırlanıyor'
                wmp = None
                try:
                    wmp = win32com.client.Dispatch("WMPlayer.OCX")
                    wmp.settings.volume = 100
                    wmp.URL = os.path.abspath(audio_path)
                    wmp.controls.play()
                    deadline = time.monotonic() + 30
                    started = False
                    while time.monotonic() < deadline:
                        pythoncom.PumpWaitingMessages()
                        state = wmp.playState
                        if state == 3 and wmp.controls.currentPosition > 0:
                            self.audio_state = 'Çalıyor'
                            started = True
                        if started and state in (1, 8):
                            self.audio_state = 'Oynatma tamamlandı'
                            return
                        if wmp.error.errorCount:
                            break
                        time.sleep(.05)
                    self.audio_state = 'Ses oynatılamadı'
                except Exception:
                    self.audio_state = 'Ses oynatılamadı'
                finally:
                    wmp = None
                    pythoncom.CoUninitialize()
        worker = threading.Thread(target=_play, daemon=True)
        worker.start()
        return worker

    def prepare_audio(self, name, gender):
        if not valid_name(name) or gender not in ('erkek', 'kadin'):
            return False
        safe_id = hashlib.sha256(name.encode('utf-8')).hexdigest()[:24]
        with self.lock:
            filename = self.known_faces.get(name, {}).get('audio_file', f'greet_{safe_id}.mp3')
        if os.path.basename(filename) != filename:
            return False
        audio_path = os.path.join(AUDIO_DIR, filename)
        with self.audio_lock:
            if os.path.isfile(audio_path) and os.path.getsize(audio_path) > 0:
                return True
            fd, temporary = tempfile.mkstemp(dir=AUDIO_DIR, suffix='.mp3')
            os.close(fd)
            try:
                title = 'Bey' if gender == 'erkek' else 'Hanım'
                if not self.generate_audio(f'{name} {title} hoş geldiniz.', temporary):
                    return False
                if os.path.getsize(temporary) == 0:
                    return False
                os.replace(temporary, audio_path)
                return True
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

    def register_or_add_angle(self, name, gender, frame_bgr, target_box=None):
        """
        Kişi kaydetme veya açı ekleme fonksiyonu.
        Kadrajda birden fazla yüz varsa:
        1. target_box belirtildiyse o yüzü seçer.
        2. name zaten kayıtlıysa, o kişiye en çok benzeyen yüzü seçer (yeni açı ekleme).
        3. name yeni bir kişiyse, kadrajdaki KAYITLI OLMAYAN (YENİ/MİSAFİR) yüzü otomatik seçer!
        """
        if not valid_name(name) or gender not in ('erkek', 'kadin'):
            return False, 'Geçersiz ad veya hitap.'
        name = name.strip()
        if self.database_error:
            return False, 'Veritabanı okunamadı; önce yedekten kurtarın.'
        title = 'Bey' if gender == 'erkek' else 'Hanım'
        greeting = f'{name} {title} hoş geldiniz.'
        safe_id = hashlib.sha256(name.encode('utf-8')).hexdigest()[:24]
        with self.lock:
            audio_filename = self.known_faces.get(name, {}).get('audio_file', f'greet_{safe_id}.mp3')
        if not self.prepare_audio(name, gender):
            return False, 'Karşılama sesi üretilemedi. İnternet bağlantısını kontrol edip tekrar deneyin.'
        with self.lock:
            h, w = frame_bgr.shape[:2]
            target_w = 640
            target_h = int(h * (target_w / w))
            small = cv2.resize(frame_bgr, (target_w, target_h))
            
            self.detector.setInputSize((target_w, target_h))
            _, faces = self.detector.detect(small)
            
            if faces is None or len(faces) == 0:
                return False, "Kamerada yüz algılanamadı. Lütfen kameraya doğru bakın."
                
            valid_faces = [f for f in faces if not (np.isnan(f).any() or np.isinf(f).any())]
            if not valid_faces:
                return False, "Yüz koordinatları okunamadı. Lütfen tekrar deneyin."
                
            scale_x = w / float(target_w)
            scale_y = h / float(target_h)
            
            face_candidates = []
            for idx, f in enumerate(valid_faces):
                try:
                    aligned = self.recognizer.alignCrop(small, f)
                    feat = self.recognizer.feature(aligned)
                except Exception:
                    continue
                    
                fx = int(f[0] * scale_x)
                fy = int(f[1] * scale_y)
                fbw = int(f[2] * scale_x)
                fbh = int(f[3] * scale_y)
                
                # Bu yüz veri tabanındaki kayıtlı kişilerden birine uyuyor mu?
                best_known_name = None
                best_known_sim = 0.0
                for kname, kinfo in self.known_faces.items():
                    for kfeat in kinfo.get("features", []):
                        sim = self.recognizer.match(feat, kfeat, cv2.FaceRecognizerSF_FR_COSINE)
                        if sim > best_known_sim:
                            best_known_sim = sim
                            best_known_name = kname
                            
                is_already_known = (best_known_sim >= 0.50)
                
                face_candidates.append({
                    "index": idx,
                    "raw_face": f,
                    "box": (fx, fy, fbw, fbh),
                    "aligned": aligned,
                    "feature": feat,
                    "area": f[2] * f[3],
                    "best_known_name": best_known_name,
                    "best_known_sim": best_known_sim,
                    "is_already_known": is_already_known
                })
                
            if not face_candidates:
                return False, "Yüz analizi yapılamadı. Lütfen tekrar deneyin."
                
            selected_candidate = None
            
            # Kural 1: Kullanıcı UI üzerinden belirli bir yüz seçtiyse (target_box)
            if target_box is not None and len(target_box) == 4:
                best_match_score = -1.0
                for cand in face_candidates:
                    iou = compute_box_iou(cand["box"], target_box)
                    c_dist = compute_box_norm_dist(cand["box"], target_box)
                    match_score = (iou * 2.5) + max(0.0, 1.4 - c_dist)
                    if match_score > best_match_score:
                        best_match_score = match_score
                        selected_candidate = cand
            
            # Kural 2: Mevcut bir kişiye YENİ AÇI ekleniyorsa -> O kişiye en çok benzeyen yüzü otomatik seç
            elif name in self.known_faces:
                target_sim = -1.0
                for cand in face_candidates:
                    sim_to_name = 0.0
                    for kfeat in self.known_faces[name].get("features", []):
                        sim = self.recognizer.match(cand["feature"], kfeat, cv2.FaceRecognizerSF_FR_COSINE)
                        if sim > sim_to_name:
                            sim_to_name = sim
                    if sim_to_name > target_sim:
                        target_sim = sim_to_name
                        selected_candidate = cand
                        
            # Kural 3: YENİ BİR KİŞİ kaydediliyorsa -> Kadrajda kayıtlı olmayan (Misafir/Yeni) yüzü otomatik seç!
            else:
                unregistered_cands = [c for c in face_candidates if not c["is_already_known"]]
                if unregistered_cands:
                    selected_candidate = max(unregistered_cands, key=lambda c: c["area"])
                else:
                    selected_candidate = min(face_candidates, key=lambda c: c["best_known_sim"])
                    
            if selected_candidate is None:
                selected_candidate = max(face_candidates, key=lambda c: c["area"])
                
            aligned_face = selected_candidate["aligned"]
            feature = selected_candidate["feature"]
            
            name = name.strip()
            gender = gender.lower().strip()
            title = "Bey" if gender in ["erkek", "male", "bay"] else "Hanım"
            greeting = f"{name} {title} hoş geldiniz."
            
            if name in self.known_faces:
                # Tutarlılık kontrolü
                existing_feats = self.known_faces[name].get("features", [])
                if existing_feats:
                    sim_to_existing = max([self.recognizer.match(feature, f, cv2.FaceRecognizerSF_FR_COSINE) for f in existing_feats])
                    if sim_to_existing < 0.38:
                        return False, f"Güvenlik Uyarısı: Algılanan yüz {name} adlı kişinin mevcut yüzüne benzemiyor (%{int(sim_to_existing*100)}). Karışıklığı önlemek için kayıt reddedildi."

                previous = copy.deepcopy(self.known_faces[name])
                self.known_faces[name]["features"].append(feature)
                angle_num = len(self.known_faces[name]["features"])
                img_path = os.path.join(FACES_DIR, f"{safe_id}_angle_{angle_num}.jpg")
                if not cv2.imwrite(img_path, aligned_face):
                    self.known_faces[name] = previous
                    return False, 'Yüz görseli kaydedilemedi.'
                try:
                    self.save_database()
                except OSError:
                    self.known_faces[name] = previous
                    return False, 'Veritabanı yazılamadı; değişiklik uygulanmadı.'
                return True, f"{name} için yeni açı başarıyla eklendi! (Toplam {angle_num} kaliteli açı)"
            else:
                img_path = os.path.join(FACES_DIR, f"{safe_id}_angle_1.jpg")
                if not cv2.imwrite(img_path, aligned_face):
                    return False, "Yüz görseli kaydedilemedi."
                self.known_faces[name] = {
                    "name": name,
                    "gender": gender,
                    "title": title,
                    "greeting": greeting,
                    "audio_file": audio_filename,
                    "features": [feature]
                }
                try:
                    self.save_database()
                except OSError:
                    self.known_faces.pop(name, None)
                    return False, 'Veritabanı yazılamadı; değişiklik uygulanmadı.'
                return True, f"{name} {title} başarıyla eklendi! (1. Açı kaydedildi)"

    def delete_person(self, name):
        with self.lock:
            if self.database_error:
                return False
            if name in self.known_faces:
                previous = self.known_faces.pop(name)
                try:
                    self.save_database()
                except OSError:
                    self.known_faces[name] = previous
                    return False
                self.active_session.pop(name, None)
                self.last_seen_time.pop(name, None)
                self.last_greeted_time.pop(name, None)
                self.consecutive_counter.pop(name, None)
                for tid, trk in list(self.active_tracks.items()):
                    if trk.get("locked_name") == name:
                        trk["locked_name"] = None
                        trk["locked_score"] = 0.0
                return True
            return False

    def reset_session(self, name=None):
        with self.lock:
            if name:
                self.active_session[name] = False
                self.last_seen_time[name] = 0
                self.consecutive_counter[name] = 0
                for tid, trk in list(self.active_tracks.items()):
                    if trk.get("locked_name") == name:
                        trk["locked_name"] = None
                        trk["locked_score"] = 0.0
            else:
                self.active_session.clear()
                self.last_seen_time.clear()
                self.consecutive_counter.clear()
                self.active_tracks.clear()
            return True

    def get_person_status(self, name):
        now = time.time()
        is_in_session = self.active_session.get(name, False)
        last_seen = self.last_seen_time.get(name, 0)
        
        if not is_in_session:
            return {"status": "ready", "badge": "badge-ready", "text": "● Selamlamaya Hazır (Yeni Giriş)"}
            
        time_since_seen = now - last_seen
        if time_since_seen < 3.5:
            return {"status": "present", "badge": "badge-present", "text": "● Şu an Kadrajda (Sessiz)"}
        else:
            time_absent = int(time_since_seen)
            time_remaining = self.ABSENCE_RESET_TIME - time_absent
            if time_remaining > 0:
                rem_min = int(time_remaining // 60)
                rem_sec = int(time_remaining % 60)
                return {
                    "status": "absent_counting",
                    "badge": "badge-cooldown",
                    "text": f"⏳ Ayrıldı ({int(time_absent // 60)} dk oldu - {rem_min} dk sonra sıfırlanır)"
                }
            else:
                return {"status": "ready", "badge": "badge-ready", "text": "● Selamlamaya Hazır (20 dk doldu)"}

    def process_frame(self, frame_bgr):
        with self.lock:
            h, w = frame_bgr.shape[:2]
            target_w = 640
            target_h = int(h * (target_w / w))
            small = cv2.resize(frame_bgr, (target_w, target_h))
            
            self.detector.setInputSize((target_w, target_h))
            _, faces = self.detector.detect(small)
            
            detections = []
            now = time.time()
            current_frame_people = set()
            
            # 1. 20 DAKİKA KESİNTİSİZ YOKLUK KONTROLÜ:
            for name, in_session in list(self.active_session.items()):
                if in_session:
                    last_seen = self.last_seen_time.get(name, 0)
                    time_absent = now - last_seen
                    if time_absent >= self.ABSENCE_RESET_TIME:
                        self.active_session[name] = False
                        self.consecutive_counter[name] = 0
                        print(f"[FaceEngine] {name} 20 dakika boyunca kamerada görülmedi. Ziyaret oturumu sıfırlandı.")

            # 2. KADRAJDAN ÇIKAN YÜZ TRACK'LERİNİ TEMİZLE (KADRAJDAN ÇIKTI KONTROLÜ):
            expired_track_ids = []
            for tid, trk in list(self.active_tracks.items()):
                if (now - trk["last_seen"]) > self.TRACK_MAX_ABSENCE:
                    expired_track_ids.append(tid)
            for tid in expired_track_ids:
                removed_track = self.active_tracks.pop(tid, None)
                if removed_track and removed_track.get("locked_name"):
                    print(f"[FaceEngine] {removed_track['locked_name']} kadrajdan ayrıldı, yüz kilidi kaldırıldı.")
            
            if faces is not None:
                scale_x = w / float(target_w)
                scale_y = h / float(target_h)
                
                # Koordinatları hazırla ve geçerli yüzleri filtrele
                valid_detections = []
                for face in faces:
                    if np.isnan(face).any() or np.isinf(face).any():
                        continue
                    x = int(max(0, face[0] * scale_x))
                    y = int(max(0, face[1] * scale_y))
                    bw = int(max(10, face[2] * scale_x))
                    bh = int(max(10, face[3] * scale_y))
                    valid_detections.append((face, (x, y, bw, bh)))
                
                # Mevcut aktif track'lerle eşleştir (IoU ve normalize mesafe)
                match_candidates = []
                for d_idx, (_, box) in enumerate(valid_detections):
                    for tid, trk in self.active_tracks.items():
                        iou = compute_box_iou(box, trk["box"])
                        c_dist = compute_box_norm_dist(box, trk["box"])
                        if iou > 0.15 or c_dist < 1.4:
                            match_score = (iou * 2.5) + max(0.0, 1.4 - c_dist)
                            match_candidates.append((match_score, d_idx, tid))
                            
                match_candidates.sort(key=lambda item: item[0], reverse=True)
                assigned_dets = {}
                assigned_trks = set()
                for score, d_idx, tid in match_candidates:
                    if d_idx not in assigned_dets and tid not in assigned_trks:
                        assigned_dets[d_idx] = tid
                        assigned_trks.add(tid)
                        
                for d_idx, (face, (x, y, bw, bh)) in enumerate(valid_detections):
                    # Track ataması veya yeni track oluşturma
                    if d_idx in assigned_dets:
                        tid = assigned_dets[d_idx]
                        trk = self.active_tracks[tid]
                        trk["box"] = (x, y, bw, bh)
                        trk["last_seen"] = now
                    else:
                        tid = self.next_track_id
                        self.next_track_id += 1
                        trk = {
                            "track_id": tid,
                            "box": (x, y, bw, bh),
                            "locked_name": None,
                            "locked_score": 0.0,
                            "last_seen": now
                        }
                        self.active_tracks[tid] = trk

                    # Yüz özellik çıkarımı ve veri tabanı benzerlik hesabı
                    feature = None
                    try:
                        aligned = self.recognizer.alignCrop(small, face)
                        feature = self.recognizer.feature(aligned)
                    except Exception:
                        feature = None
                        
                    scores = []
                    if feature is not None:
                        for name, info in self.known_faces.items():
                            person_max_sim = 0.0
                            for feat_angle in info.get("features", []):
                                sim = self.recognizer.match(feature, feat_angle, cv2.FaceRecognizerSF_FR_COSINE)
                                if sim > person_max_sim:
                                    person_max_sim = sim
                            scores.append((name, person_max_sim))
                        scores.sort(key=lambda s: s[1], reverse=True)
                        
                    raw_matched_name = None
                    raw_score = 0.0
                    if scores:
                        top_name, top_score = scores[0]
                        second_score = scores[1][1] if len(scores) > 1 else 0.0
                        raw_score = top_score
                        
                        # %60 Eşik ve %8 Fark Güvenlik Kontrolü
                        if top_score >= self.MATCH_THRESHOLD:
                            if len(scores) == 1 or (top_score - second_score >= self.AMBIGUITY_MARGIN):
                                raw_matched_name = top_name

                    # ========================================================
                    # Her karede güncel eşleşme gerekir.
                    if raw_matched_name and raw_score >= self.LOCK_THRESHOLD:
                        trk["locked_name"] = raw_matched_name
                        trk["locked_score"] = max(trk.get("locked_score", 0.0), raw_score)

                    matched_name = raw_matched_name
                    best_score = raw_score
                    is_confident = matched_name is not None
                    greeted = False
                    
                    if is_confident and matched_name:
                        first_in_frame = matched_name not in current_frame_people
                        current_frame_people.add(matched_name)
                        info = self.known_faces[matched_name]
                        
                        if first_in_frame:
                            self.consecutive_counter[matched_name] = self.consecutive_counter.get(matched_name, 0) + 1
                        is_in_session = self.active_session.get(matched_name, False)
                        
                        pct = int(best_score * 100)
                        if is_in_session:
                            label = f"{info['name']} {info['title']} (%{pct}) [Kadrajda]"
                            box_color = (0, 200, 100)  # Sakin yeşil
                        else:
                            label = f"{info['name']} {info['title']} (%{pct}) [Yeni Giriş]"
                            box_color = (0, 255, 0)  # Parlak yeşil
                            
                        # Selamlama Kuralı (Oturumda değilse ve 3 kare görüldüyse selamla)
                        if not is_in_session and self.consecutive_counter[matched_name] >= self.CONSECUTIVE_REQUIRED:
                            self.active_session[matched_name] = True
                            self.last_greeted_time[matched_name] = now
                            self.last_seen_time[matched_name] = now
                            self.consecutive_counter[matched_name] = 0
                            greeted = True
                            
                            audio_path = os.path.join(AUDIO_DIR, info["audio_file"])
                            self.play_audio_local(audio_path)
                            self.latest_greet_event = {
                                "name": matched_name,
                                "greeting": info["greeting"],
                                "audio_url": f"/audio/{info['audio_file']}",
                                "time": time.time_ns()
                            }
                        else:
                            # Mekanda oturduğu sürece asla tekrar ses çıkarmaz, yokluk sayacını sıfır tutar
                            self.last_seen_time[matched_name] = now
                    else:
                        if scores and scores[0][1] > 0.40:
                            label = f"Belirsiz Yüz (%{int(scores[0][1]*100)})"
                            box_color = (0, 140, 255)
                        else:
                            label = "Ziyaretci / Misafir"
                            box_color = (150, 150, 150)

                    # Küçük önizleme resmi (Thumbnail) oluştur (UI'da yüz seçimi için)
                    pad = int(min(bw, bh) * 0.15)
                    x1 = max(0, x - pad)
                    y1 = max(0, y - pad)
                    x2 = min(frame_bgr.shape[1], x + bw + pad)
                    y2 = min(frame_bgr.shape[0], y + bh + pad)
                    face_crop = frame_bgr[y1:y2, x1:x2]
                    thumb_b64 = ""
                    if face_crop.size > 0:
                        try:
                            thumb = cv2.resize(face_crop, (72, 72))
                            _, enc = cv2.imencode('.jpg', thumb, [cv2.IMWRITE_JPEG_QUALITY, 70])
                            thumb_b64 = "data:image/jpeg;base64," + base64.b64encode(enc).decode('ascii')
                        except Exception:
                            thumb_b64 = ""

                    is_known = (matched_name is not None and matched_name in self.known_faces)
                            
                    detections.append({
                        "box": (x, y, bw, bh),
                        "label": label,
                        "color": box_color,
                        "name": matched_name,
                        "greeted": greeted,
                        "crop_b64": thumb_b64,
                        "is_known": is_known,
                        "score": best_score
                    })
                    
            for name in list(self.consecutive_counter.keys()):
                if name not in current_frame_people:
                    self.consecutive_counter[name] = 0
                    
            return detections
