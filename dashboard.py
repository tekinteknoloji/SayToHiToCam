import os
import cv2
import time
import json
import threading
from datetime import datetime
import secrets
import math
import webbrowser
import ipaddress
from urllib.parse import urlsplit
from app_support import CameraStore, valid_name
from flask import Flask, Response, render_template_string, jsonify, request, send_from_directory, session, redirect
from face_engine import FaceGreetingEngine, FACES_DIR, AUDIO_DIR

app = Flask(__name__)
app.secret_key = secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict', MAX_CONTENT_LENGTH=16384)
@app.before_request
def protect_panel():
    def local_address(value):
        try:
            address = ipaddress.ip_address(value)
            return address.is_loopback or any(address in network for network in (
                ipaddress.ip_network('10.0.0.0/8'), ipaddress.ip_network('172.16.0.0/12'),
                ipaddress.ip_network('192.168.0.0/16')) if address.version == network.version)
        except ValueError:
            return False
    hostname = urlsplit(request.host_url).hostname
    if not local_address(request.remote_addr or '') or not (hostname == 'localhost' or local_address(hostname or '')):
        return 'Panel yalnız yerel ağdan kullanılabilir.', 403
    if request.method == 'POST' and (not session.get('csrf') or request.headers.get('X-CSRF-Token') != session['csrf']):
        return jsonify(message='Oturum doğrulanamadı; sayfayı yenileyin.'), 403
    if not session.get('csrf'):
        session['csrf'] = secrets.token_hex(24)

@app.route('/login')
def login():
    return redirect('/')


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT_DIR = os.path.join(BASE_DIR, "snapshots")
RECORDING_DIR = os.path.join(BASE_DIR, "recordings")

os.makedirs(SNAPSHOT_DIR, exist_ok=True)
os.makedirs(RECORDING_DIR, exist_ok=True)

def open_camera(selected):
    if selected['kind'] == 'ip':
        return cv2.VideoCapture(selected['source'], cv2.CAP_FFMPEG,
            [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 3000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 3000])
    return cv2.VideoCapture(selected['source'], cv2.CAP_DSHOW if os.name == 'nt' else cv2.CAP_ANY)


class Preview:
    """One shared secondary stream, released when nobody is watching."""
    def __init__(self):
        self.lock = threading.Lock()
        self.source = self.jpeg = None
        self.deadline = self.updated = 0

    def read(self, camera):
        with self.lock:
            now = time.monotonic()
            if self.source is None:
                self.source = camera['source']
                self.deadline = now + 8
                threading.Thread(target=self.run, args=(camera,), daemon=True).start()
            if self.deadline == 0 or self.source != camera['source']:
                return None, 409
            self.deadline = now + 8
            return (self.jpeg, 200) if self.jpeg and now-self.updated < 2 else (None, 202)

    def stop(self):
        with self.lock:
            self.deadline = 0
            self.jpeg = None

    def run(self, camera):
        cap = None
        try:
            while time.monotonic() < self.deadline:
                if cap is None:
                    cap = open_camera(camera)
                ok, frame = cap.read()
                if not ok or frame is None:
                    with self.lock:
                        self.jpeg = None
                    cap.release()
                    cap = None
                    time.sleep(.6)
                    continue
                if time.monotonic() - self.updated < .2:
                    continue
                ok, data = cv2.imencode('.jpg', frame)
                if ok:
                    with self.lock:
                        self.jpeg = data.tobytes()
                        self.updated = time.monotonic()
        finally:
            if cap is not None:
                cap.release()
            with self.lock:
                self.source = self.jpeg = None


preview = Preview()


class CameraManager:
    def __init__(self, start_threads=True, engine=None, store=None):
        self.store = store or CameraStore()
        self.generation = 0
        self.frame_id = 0
        self.frame_time = 0
        self.frame_size = None
        self.source_lock = threading.RLock()
        self.camera_ip = (self.store.selected() or {}).get("name", "Kamera seçilmedi")
        self.mode = "face"  # face, normal, motion
        self.cap = None
        self.running = True
        self.lock = threading.RLock()
        
        self.latest_raw_frame = None
        self.processed_jpeg = None
        self.latest_detected_faces = []
        
        self.fps = 0
        self.fps_counter = 0
        self.fps_time = time.monotonic()
        
        # Face Recognition Engine with presence/absence 20-min rule & multi-face helpers
        self.face_engine = engine or FaceGreetingEngine()
        
        # Motion detection
        self.bg_subtractor = cv2.createBackgroundSubtractorMOG2(history=200, varThreshold=25, detectShadows=False)
        self.motion_detected = False
        
        # Recording
        self.is_recording = False
        self.video_writer = None
        self.record_filename = None
        
        # Event logs
        self.events = []
        
        # Start capture thread
        self.capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        if start_threads:
            self.capture_thread.start()
        
        # Start processing thread
        self.process_thread = threading.Thread(target=self._process_loop, daemon=True)
        if start_threads:
            self.process_thread.start()

    def set_mode(self, mode):
        with self.lock:
            self.mode = mode
            self.log_event(f"İzleme modu değiştirildi: {mode.upper()}")

    def log_event(self, text):
        ts = datetime.now().strftime("%H:%M:%S")
        self.events.insert(0, {"time": ts, "text": text})
        if len(self.events) > 50:
            self.events.pop()

    def clear_frame(self):
        with self.lock:
            self.latest_raw_frame = None
            self.processed_jpeg = None
            self.latest_detected_faces = []
            self.frame_time = 0
            self.fps = 0

    def fresh_frame(self):
        with self.lock:
            if self.latest_raw_frame is None or time.monotonic() - self.frame_time > 2:
                return None
            return self.latest_raw_frame.copy()

    def select_camera(self, camera_id):
        with self.source_lock:
            with self.lock:
                self.store.select(camera_id)
                preview.stop()
                self.generation += 1
                self.camera_ip = self.store.selected()['name']
                if self.is_recording:
                    self.toggle_record()
                self.clear_frame()
                self.frame_size = None
                self.fps_counter = 0
                self.fps_time = time.monotonic()
            with self.face_engine.lock:
                self.face_engine.active_tracks.clear()
                self.face_engine.consecutive_counter.clear()
                self.face_engine.latest_greet_event = None

    def reset_connection(self):
        with self.source_lock:
            self.clear_frame()
            with self.face_engine.lock:
                self.face_engine.active_tracks.clear()
                self.face_engine.consecutive_counter.clear()
                self.face_engine.latest_greet_event = None
            with self.lock:
                self.generation += 1
                self.fps_counter = 0
                self.fps_time = time.monotonic()

    def _capture_loop(self):
        generation = -1
        while self.running:
            try:
                with self.lock:
                    selected = self.store.selected()
                    current = self.generation
                if generation != current:
                    if self.cap is not None:
                        self.cap.release()
                    self.cap = None
                    generation = current
                if selected is None:
                    time.sleep(.2)
                    continue
                if self.cap is None:
                    self.cap = open_camera(selected)
                ret, frame = self.cap.read()
                if not ret or frame is None:
                    self.reset_connection()
                    self.cap.release()
                    self.cap = None
                    time.sleep(.5)
                    continue
                with self.lock:
                    if current != self.generation:
                        continue
                    self.latest_raw_frame = frame
                    self.frame_id += 1
                    self.frame_time = time.monotonic()
                    self.fps_counter += 1
                    elapsed = time.monotonic() - self.fps_time
                    if elapsed >= 1:
                        self.fps = round(self.fps_counter / elapsed)
                        self.fps_counter = 0
                        self.fps_time = time.monotonic()
            except Exception:
                self.reset_connection()
                if self.cap is not None:
                    self.cap.release()
                self.cap = None
                time.sleep(1)

    def _process_loop(self):
        last_motion_log_time = 0
        last_frame_id = -1
        
        while self.running:
            try:
                with self.lock:
                    frame = self.fresh_frame()
                    frame_id = self.frame_id
                    generation = self.generation
                if frame is None or frame_id == last_frame_id:
                    time.sleep(0.03)
                    continue
                last_frame_id = frame_id

                h, w = frame.shape[:2]
                target_w = 1280
                target_h = int(h * (target_w / w))
                display_frame = cv2.resize(frame, (target_w, target_h))

                # 1. Yüz Tanıma & Akıllı Ziyaretçi Selamlama Modu
                if self.mode == "face":
                    with self.source_lock:
                        if generation != self.generation:
                            continue
                        detections = self.face_engine.process_frame(display_frame)
                    with self.lock:
                        if generation == self.generation:
                            self.latest_detected_faces = detections

                    for det in detections:
                        x, y, bw, bh = det["box"]
                        color = det["color"]
                        label = det["label"]
                        
                        cv2.rectangle(display_frame, (x, y), (x + bw, y + bh), color, 2)
                        
                        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.65, 2)
                        cv2.rectangle(display_frame, (x, y - th - 12), (x + tw + 10, y), color, -1)
                        cv2.putText(display_frame, label, (x + 5, y - 6), 
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 0), 2)
                        
                        if det["greeted"]:
                            self.log_event(f"🎉 Karşılandı: {det['name']} Bey/Hanım (Ziyaret başladı)")
                            cv2.rectangle(display_frame, (0, 50), (target_w, 110), (0, 180, 0), -1)
                            cv2.putText(display_frame, f"HOS GELDINIZ: {det['name'].upper()} !", 
                                        (40, 92), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 3)

                # 2. Hareket Algılama Modu
                elif self.mode == "motion":
                    with self.lock:
                        self.latest_detected_faces = []

                    small = cv2.resize(display_frame, (640, 360))
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                    blur = cv2.GaussianBlur(gray, (21, 21), 0)
                    fg_mask = self.bg_subtractor.apply(blur)
                    
                    _, thresh = cv2.threshold(fg_mask, 200, 255, cv2.THRESH_BINARY)
                    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    
                    motion_boxes = 0
                    for c in contours:
                        if cv2.contourArea(c) > 600:
                            motion_boxes += 1
                            x, y, bw, bh = cv2.boundingRect(c)
                            sx = int(x * (target_w / 640))
                            sy = int(y * (target_h / 360))
                            sbw = int(bw * (target_w / 640))
                            sbh = int(bh * (target_h / 360))
                            cv2.rectangle(display_frame, (sx, sy), (sx + sbw, sy + sbh), (0, 0, 255), 2)
                    
                    self.motion_detected = motion_boxes > 0
                    if self.motion_detected:
                        cv2.putText(display_frame, "! HAREKET ALGILANDI !", (30, 80), 
                                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 3)
                        if time.time() - last_motion_log_time > 4:
                            self.log_event(f"Hareket algılandı ({self.camera_ip})")
                            last_motion_log_time = time.time()
                else:
                    with self.lock:
                        self.latest_detected_faces = []

                # Video kaydı
                with self.lock:
                    if generation != self.generation:
                        continue
                    self.frame_size = (target_w, target_h)
                    if self.is_recording and self.video_writer:
                        self.video_writer.write(cv2.resize(display_frame, self.record_size))

                # Bilgi Başlığı
                ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                rec_status = " [● KAYIT ALINIYOR]" if self.is_recording else ""
                status_text = f"{self.camera_ip} | {ts_str} | FPS: {self.fps} | MOD: {self.mode.upper()}{rec_status}"
                cv2.putText(display_frame, status_text, (20, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 2)

                ret, jpeg = cv2.imencode('.jpg', display_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if ret:
                    with self.lock:
                        if generation == self.generation:
                            self.processed_jpeg = jpeg.tobytes()

                time.sleep(0.02)
            except Exception as e:
                print(f"[ProcessLoop] Hata: {e}")
                time.sleep(0.05)

    def capture_snapshot(self):
        with self.lock:
            frame = self.fresh_frame()
            if frame is None:
                return None
            
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename = f"snap_kamera1_{ts}.jpg"
        filepath = os.path.join(SNAPSHOT_DIR, filename)
        if not cv2.imwrite(filepath, frame):
            return None
        self.log_event(f"Fotoğraf kaydedildi: {filename}")
        return filename

    def toggle_record(self):
        with self.lock:
            if not self.is_recording:
                if self.fresh_frame() is None or not self.frame_size:
                    return {"status": "error", "message": "Kameradan güncel görüntü bekleniyor."}
                ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                self.record_filename = f"rec_kamera1_{ts}.mp4"
                filepath = os.path.join(RECORDING_DIR, self.record_filename)
                fourcc = cv2.VideoWriter_fourcc(*'mp4v')
                self.record_size = self.frame_size
                self.video_writer = cv2.VideoWriter(filepath, fourcc, max(1, self.fps or 20), self.record_size)
                if not self.video_writer.isOpened():
                    self.video_writer.release()
                    self.video_writer = None
                    return {"status": "error", "message": "Video dosyası açılamadı."}
                self.is_recording = True
                self.log_event(f"Video kaydı başladı: {self.record_filename}")
                return {"status": "started", "file": self.record_filename}
            else:
                self.is_recording = False
                if self.video_writer:
                    self.video_writer.release()
                    self.video_writer = None
                fname = self.record_filename
                self.record_filename = None
                self.log_event(f"Video kaydı tamamlandı: {fname}")
                return {"status": "stopped", "file": fname}

cam_mgr = None

HTML_PAGE = """
<!DOCTYPE html>
<html lang="tr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Akıllı Müşteri Karşılama & Yüz Tanıma Paneli</title>
    <style>
        :root {
            --bg-dark: #080c14;
            --card-bg: #111827;
            --accent: #38bdf8;
            --accent-green: #22c55e;
            --accent-red: #ef4444;
            --accent-purple: #a855f7;
            --accent-orange: #f97316;
            --border: #1f293d;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: var(--bg-dark);
            color: var(--text-main);
            padding: 18px 24px;
        }
        .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding-bottom: 14px;
            border-bottom: 1px solid var(--border);
            margin-bottom: 18px;
        }
        .title h1 {
            font-size: 22px;
            font-weight: 700;
            color: var(--accent);
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .title p {
            font-size: 13px;
            color: var(--text-muted);
            margin-top: 3px;
        }
        .badge {
            background: rgba(34, 197, 94, 0.15);
            color: var(--accent-green);
            border: 1px solid var(--accent-green);
            padding: 6px 14px;
            border-radius: 20px;
            font-size: 13px;
            font-weight: 600;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .badge .dot {
            width: 8px;
            height: 8px;
            background: var(--accent-green);
            border-radius: 50%;
            animation: pulse 1.5s infinite;
        }
        @keyframes pulse {
            0% { opacity: 1; transform: scale(1); }
            50% { opacity: 0.4; transform: scale(1.2); }
            100% { opacity: 1; transform: scale(1); }
        }
        .main-layout {
            display: grid;
            grid-template-columns: 1fr 420px;
            gap: 20px;
        }
        .video-card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            overflow: hidden;
            display: flex;
            flex-direction: column;
        }
        .video-wrapper {
            position: relative;
            background: #000;
            width: 100%;
            aspect-ratio: 16 / 9;
            display: flex;
            align-items: center;
            justify-content: center;
        }
        .video-wrapper img {
            width: 100%;
            height: 100%;
            object-fit: contain;
        }
        .controls-bar {
            padding: 14px 16px;
            background: #0d131f;
            border-top: 1px solid var(--border);
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
        }
        .camera-badge {
            display: flex;
            align-items: center;
            gap: 8px;
            font-size: 13px;
            color: var(--text-muted);
            background: #1e293b;
            padding: 6px 12px;
            border-radius: 6px;
            border: 1px solid var(--border);
        }
        .btn-group {
            display: flex;
            gap: 8px;
        }
        .btn {
            background: #1f293d;
            color: var(--text-main);
            border: 1px solid #334155;
            padding: 8px 14px;
            border-radius: 6px;
            font-size: 13px;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.2s ease;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        .btn:hover {
            background: #2b3952;
            border-color: var(--accent);
        }
        .btn.active {
            background: var(--accent);
            color: #000;
            font-weight: 600;
            border-color: var(--accent);
        }
        .btn.active-purple {
            background: var(--accent-purple);
            color: #fff;
            font-weight: 600;
            border-color: var(--accent-purple);
        }
        .btn-danger {
            background: rgba(239, 68, 68, 0.15);
            color: var(--accent-red);
            border-color: var(--accent-red);
        }
        .btn-danger:hover {
            background: var(--accent-red);
            color: #fff;
        }
        .btn.active-rec {
            background: var(--accent-red);
            color: #fff;
            animation: pulse 1s infinite;
        }
        .sidebar {
            display: flex;
            flex-direction: column;
            gap: 16px;
        }
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 16px;
        }
        .card-title {
            font-size: 14px;
            font-weight: 600;
            margin-bottom: 12px;
            color: var(--text-main);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .form-group {
            margin-bottom: 10px;
        }
        .form-group label {
            display: block;
            font-size: 12px;
            color: var(--text-muted);
            margin-bottom: 4px;
        }
        .form-control {
            width: 100%;
            background: #090d16;
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 8px 12px;
            color: var(--text-main);
            font-size: 13px;
        }
        .form-control:focus {
            outline: none;
            border-color: var(--accent);
        }
        .person-item {
            background: #090d16;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 10px 12px;
            margin-bottom: 8px;
            display: flex;
            flex-direction: column;
            gap: 6px;
        }
        .person-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .person-header .name {
            font-size: 14px;
            font-weight: 600;
            color: var(--accent);
        }
        .person-info {
            font-size: 11px;
            color: var(--text-muted);
            display: flex;
            justify-content: space-between;
        }
        .badge-ready {
            font-size: 11px;
            padding: 3px 8px;
            border-radius: 12px;
            background: rgba(34, 197, 94, 0.15);
            color: var(--accent-green);
            border: 1px solid var(--accent-green);
            font-weight: 600;
        }
        .badge-present {
            font-size: 11px;
            padding: 3px 8px;
            border-radius: 12px;
            background: rgba(56, 189, 248, 0.15);
            color: var(--accent);
            border: 1px solid var(--accent);
            font-weight: 600;
        }
        .badge-cooldown {
            font-size: 11px;
            padding: 3px 8px;
            border-radius: 12px;
            background: rgba(249, 115, 22, 0.15);
            color: var(--accent-orange);
            border: 1px solid var(--accent-orange);
            font-weight: 600;
        }
        .person-actions {
            display: flex;
            gap: 6px;
            margin-top: 4px;
        }
        .btn-sm {
            padding: 4px 8px;
            font-size: 11px;
            border-radius: 4px;
        }
        .event-list {
            list-style: none;
            max-height: 180px;
            overflow-y: auto;
            display: flex;
            flex-direction: column;
            gap: 6px;
        }
        .event-item {
            font-size: 12px;
            background: #090d16;
            padding: 8px 10px;
            border-radius: 6px;
            border-left: 3px solid var(--accent);
            display: flex;
            justify-content: space-between;
        }
        .event-item.greet { border-left-color: var(--accent-green); font-weight: 600; }
        .event-item.motion { border-left-color: var(--accent-red); }
        .event-time { color: var(--text-muted); font-size: 11px; }
        .guide-box {
            background: rgba(56, 189, 248, 0.08);
            border: 1px dashed rgba(56, 189, 248, 0.3);
            border-radius: 8px;
            padding: 10px 12px;
            font-size: 12px;
            color: #93c5fd;
            margin-bottom: 12px;
            line-height: 1.45;
        }
        
        /* ÇOKLU YÜZ SEÇİCİ & ÖNİZLEME STRIP STİLLERİ */
        .face-strip {
            display: flex;
            gap: 8px;
            overflow-x: auto;
            padding: 4px 2px 6px 2px;
            min-height: 85px;
            align-items: center;
        }
        .face-card {
            background: #090e17;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 6px;
            display: flex;
            flex-direction: column;
            align-items: center;
            min-width: 95px;
            max-width: 110px;
            cursor: pointer;
            transition: all 0.2s ease;
            position: relative;
        }
        .face-card:hover {
            border-color: var(--accent);
            transform: translateY(-2px);
        }
        .face-card.selected {
            border: 2px solid var(--accent);
            background: rgba(56, 189, 248, 0.12);
            box-shadow: 0 0 10px rgba(56, 189, 248, 0.4);
        }
        .face-thumb {
            width: 52px;
            height: 52px;
            border-radius: 50%;
            object-fit: cover;
            border: 2px solid var(--border);
            margin-bottom: 4px;
        }
        .face-card.selected .face-thumb {
            border-color: var(--accent);
        }
        .face-card-name {
            font-size: 11px;
            font-weight: 600;
            text-align: center;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            max-width: 90px;
        }
        .face-card-tag {
            font-size: 9px;
            padding: 2px 5px;
            border-radius: 8px;
            margin-top: 3px;
            margin-bottom: 4px;
            text-align: center;
        }
        .tag-known {
            background: rgba(34, 197, 94, 0.15);
            color: var(--accent-green);
            border: 1px solid var(--accent-green);
        }
        .tag-new {
            background: rgba(56, 189, 248, 0.15);
            color: var(--accent);
            border: 1px solid var(--accent);
            font-weight: 700;
        }
        .tag-selected-badge {
            position: absolute;
            top: 2px;
            right: 2px;
            background: var(--accent);
            color: #000;
            font-size: 8px;
            font-weight: bold;
            padding: 1px 4px;
            border-radius: 3px;
        }
        .btn-register-face {
            background: #0284c7;
            color: #fff;
            border: none;
        }
        .btn-angle {
            background: #1e293b;
            color: #94a3b8;
            border: 1px solid #334155;
        }
        .multi-badge-alert {
            background: rgba(249, 115, 22, 0.2);
            color: #fb923c;
            border: 1px solid #f97316;
            animation: pulse 1.5s infinite;
        }

        .toast {
            position: fixed;
            bottom: 24px;
            right: 24px;
            background: #1e293b;
            color: #fff;
            padding: 12px 20px;
            border-radius: 8px;
            border: 1px solid var(--accent);
            box-shadow: 0 8px 24px rgba(0,0,0,0.5);
            display: none;
            z-index: 1000;
        }
        .main-layout > *, .sidebar > *, .btn-group { min-width: 0; }
        .btn-group, .card-title { flex-wrap: wrap; }
        .card, .camera-badge { overflow-wrap: anywhere; }
        .video-wrapper { flex: none; }
        @media (max-width: 980px) {
            body { padding: 12px; }
            .main-layout { grid-template-columns: minmax(0, 1fr); gap: 12px; }
            .header { flex-wrap: wrap; gap: 10px; }
            .title h1 { font-size: 18px; }
            .controls-bar, .card { padding: 12px; }
            .btn-group { width: 100%; }
            .btn-group .btn { flex: 1 1 auto; justify-content: center; }
            .card .btn { max-width: 100%; white-space: normal; }
            #camera-select { width: 100%; }
        }
    </style>
</head>
<body>
    <div class="header">
        <div class="title">
            <h1>🎯 Akıllı Müşteri Karşılama & Yüz Tanıma</h1>
            <p>IP, USB ve dahili kamera | Akıllı yüz seçimi</p>
        </div>
        <div class="badge">
            <span class="dot"></span>
            <span id="badge-text">BAĞLANTI BEKLENİYOR</span>
        </div>
    </div>

    <div class="main-layout">
        <div class="video-card">
            <div class="video-wrapper">
                <img id="stream-img" src="/stream" alt="Canlı Kamera Yayını">
            </div>
            <div class="controls-bar">
                <div class="camera-badge">
                    <span id="camera-label">Kamera bekleniyor</span>
                </div>

                <div class="btn-group">
                    <button class="btn active-purple" id="btn-face" onclick="setMode('face')">🎯 Yüz Tanıma & Selamlama</button>
                    <button class="btn" id="btn-normal" onclick="setMode('normal')">📹 Normal</button>
                    <button class="btn" id="btn-motion" onclick="setMode('motion')">⚡ Hareket</button>
                </div>

                <div class="btn-group">
                    <button class="btn" onclick="takeSnapshot()">📸 Fotoğraf Çek</button>
                    <button class="btn btn-danger" id="btn-record" onclick="toggleRecord()">🔴 Kayıt</button>
                </div>
            </div>
        </div>

        <div class="sidebar">
            <div class="card">
                <div class="card-title">📷 Kamera seçimi</div>
                <select id="camera-select" class="form-control" aria-label="Kayıtlı kameralar"></select>
                <button class="btn" onclick="activateCamera()">Seçilen kameraya bağlan</button>
                <button class="btn" onclick="togglePreview()">İkinci görüntüyü aç / kapat</button>
                <p id="preview-note" role="status"></p>
                <img hidden id="preview" alt="İkinci kamera" style="width:100%">
                <details style="margin-top:12px"><summary>Kamera ekle</summary>
                    <button class="btn" onclick="discoverCameras()">Yerel kameraları bul</button>
                    <select hidden id="devices" aria-label="Bulunan kameralar" class="form-control" onchange="useDevice()"></select>
                    <label>Kamera adı<input id="camera-name" class="form-control" maxlength="80" placeholder="Örn. Giriş kamerası"></label>
                    <label>Bağlantı türü<select id="camera-kind" class="form-control" onchange="cameraKindChanged()">
                        <option value="ip">IP / Ağ kamerası</option><option value="usb">USB kamera</option><option value="integrated">Dahili kamera</option>
                    </select></label>
                    <label id="source-label">Akış adresi</label>
                    <input id="camera-source" class="form-control" type="password" autocomplete="off" placeholder="rtsp://kullanıcı:şifre@192.168.1.10:554/akış">
                    <p id="source-help" style="font-size:12px">Kameranızın tam RTSP veya HTTP görüntü akış adresini girin.</p>
                    <button class="btn" onclick="addCamera()">Kaydet</button>
                </details>
                <p id="audio-state" role="status"></p>
                <p id="camera-state" role="status" style="font-size:12px">Bağlantı durumu bekleniyor.</p>
            </div>
            <!-- Akıllı Kural Bilgilendirmesi -->
            <div class="guide-box">
                🛡️ <strong>Akıllı Ziyaret Kuralı:</strong> Müşteri geldiğinde 1 kez selamlanır. Kamera açısında oturduğu sürece saatler geçse de tekrar selamlamaz. Müşteri ayrılıp <strong>kesintisiz 20 dakika boyunca hiç görünmez ise</strong>, sonraki gelişinde tekrar selamlar.
            </div>

            <!-- Kişi Kaydetme Kartı -->
            <div class="card">
                <div class="card-title">👤 Yeni Kişi Kaydet (Yüz Ekle)</div>
                
                <!-- Kadrajdaki Canlı Yüzler (Çoklu Yüz Kolaylaştırıcı) -->
                <div id="multi-face-section" style="margin-bottom: 12px; background: #0c1322; padding: 10px; border-radius: 8px; border: 1px solid var(--border);">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <span style="font-size: 12px; font-weight: 600; color: var(--accent);">
                            👁️ Kadrajdaki Yüzler (<span id="detected-face-count">0</span>):
                        </span>
                        <span id="multi-face-badge" style="font-size: 11px; padding: 2px 8px; border-radius: 4px; display: none;"></span>
                    </div>
                    <div id="faces-strip" class="face-strip">
                        <p style="font-size: 12px; color: var(--text-muted); padding: 4px;">Şu an kadrajda yüz algılanmıyor.</p>
                    </div>
                    <div id="selected-face-info" style="display: none; font-size: 11px; color: var(--accent); margin-top: 4px; background: rgba(56,189,248,0.1); padding: 5px 8px; border-radius: 4px;">
                        🎯 <strong>Seçilen Yüz:</strong> <span id="selected-face-desc"></span>
                        <button onclick="clearSelectedFace()" style="background: none; border: none; color: #ef4444; cursor: pointer; float: right; font-size: 11px; font-weight: bold;">[Vazgeç / Otomatik]</button>
                    </div>
                </div>

                <div class="form-group">
                    <label>Kişi Adı:</label>
                    <input type="text" id="person-name" class="form-control" placeholder="Örn: Hüseyin">
                </div>
                <div class="form-group">
                    <label>Cinsiyet (Hitap):</label>
                    <select id="person-gender" class="form-control">
                        <option value="erkek">Erkek (Örn: Hüseyin Bey Hoşgeldiniz)</option>
                        <option value="kadin">Kadın (Örn: Ayşe Hanım Hoşgeldiniz)</option>
                    </select>
                </div>
                <div style="display: flex; gap: 8px; margin-top: 6px;">
                    <button class="btn" style="flex: 1; justify-content: center; background: #2563eb; color: #fff;" onclick="registerSingleAngle()">
                        📸 Tek Açı Çek
                    </button>
                    <button class="btn" style="flex: 1.3; justify-content: center; background: #7c3aed; color: #fff;" onclick="registerAuto3Angles()">
                        🚀 3 Açı Otomatik Çek
                    </button>
                </div>
            </div>

            <!-- Kayıtlı Kişiler ve Durumları -->
            <div class="card">
                <div class="card-title">
                    <span>👥 Kayıtlı Kişiler (<span id="person-count">0</span>)</span>
                    <button class="btn btn-sm" onclick="resetAllCooldowns()" title="Tüm ziyaret oturumlarını sıfırla">🔄 Tümü Sıfırla</button>
                </div>
                <div id="people-list">
                    <p style="font-size: 12px; color: var(--text-muted);">Henüz kayıtlı kişi yok.</p>
                </div>
            </div>

            <!-- Olay Günlüğü -->
            <div class="card">
                <div class="card-title">
                    <span>📋 Olay & Selamlama Günlüğü</span>
                    <span style="font-size: 11px; color: var(--text-muted);" id="stat-fps">0 FPS</span>
                </div>
                <ul class="event-list" id="event-list">
                    <li class="event-item">
                        <span>Sistem aktif. %70 kilit koruması ve çoklu yüz seçici devrede.</span>
                        <span class="event-time">Şimdi</span>
                    </li>
                </ul>
            </div>
        </div>
    </div>

    <div class="toast" id="toast"></div>

    <script>
        const nativeFetch = window.fetch.bind(window);
        window.fetch = (url, options = {}) => {
            options.headers = {...(options.headers || {}), 'X-CSRF-Token': {{ csrf|tojson }}};
            return nativeFetch(url, options);
        };
        const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
        const arg = value => esc(JSON.stringify(value));
        async function discoverCameras() {
            const list = document.getElementById('devices');
            const res = await fetch('/api/devices');
            const items = res.ok ? await res.json() : [];
            list.replaceChildren(...items.map(c => new Option(c.name, c.index)));
            list.hidden = !items.length;
            if (items.length) useDevice();
            else showToast('Kamera bulunamadı. Cihaz numarasını elle girebilirsiniz.');
        }
        function useDevice() {
            const list = document.getElementById('devices');
            const name = list.selectedOptions[0].text;
            document.getElementById('camera-name').value = name;
            document.getElementById('camera-kind').value = /integrated|dahili|built-in/i.test(name) ? 'integrated' : 'usb';
            cameraKindChanged();
            document.getElementById('camera-source').value = list.value;
        }
        let previewSession = null;
        function stopPreview() {
            previewSession?.abort();
            previewSession = null;
            const img = document.getElementById('preview');
            img.hidden = true;
            if (img.src) URL.revokeObjectURL(img.src);
            img.removeAttribute('src');
            document.getElementById('preview-note').textContent = '';
        }
        async function togglePreview() {
            if (previewSession) return stopPreview();
            const id = document.getElementById('camera-select').value;
            if (!id) return showToast('Önce kamera ekleyin.');
            const controller = new AbortController();
            previewSession = controller;
            const {signal} = controller;
            const img = document.getElementById('preview');
            const note = document.getElementById('preview-note');
            while (!signal.aborted) {
                try {
                    const r = await fetch('/api/preview/' + encodeURIComponent(id), {signal});
                    if (signal.aborted) return;
                    if (r.status === 409 || r.status === 404) {
                        stopPreview();
                        return showToast('Farklı bir kamera seçin. Önceki bağlantının kapanması 8 saniye sürebilir.');
                    }
                    if (r.status === 200) {
                        const blob = await r.blob();
                        if (signal.aborted) return;
                        if (img.src) URL.revokeObjectURL(img.src);
                        img.src = URL.createObjectURL(blob);
                        img.hidden = false;
                        note.textContent = 'İkinci kamera · yalnız izleme';
                    } else { img.hidden = true; note.textContent = 'İkinci kamera bağlanıyor…'; }
                } catch {
                    if (signal.aborted) return;
                    img.hidden = true;
                    note.textContent = 'Bağlantı tekrar deneniyor…';
                }
                await new Promise(resolve => setTimeout(resolve, 350));
            }
        }
        async function loadCameras() {
            const data = await (await fetch('/api/cameras')).json();
            const select = document.getElementById('camera-select');
            select.replaceChildren(...data.cameras.map(c => {
                const o = new Option(c.name + ' · ' + ({ip:'IP',usb:'USB',integrated:'Dahili'}[c.kind]), c.id);
                o.selected = c.id === data.active; return o;
            }));
        }
        function cameraKindChanged() {
            const local = document.getElementById('camera-kind').value !== 'ip';
            const source = document.getElementById('camera-source');
            source.type = local ? 'number' : 'password'; source.value = local ? '0' : '';
            source.min = '0'; source.max = '20';
            source.placeholder = local ? '0' : 'rtsp://kullanıcı:şifre@kamera:554/akış';
            document.getElementById('source-label').textContent = local ? 'Cihaz numarası' : 'Akış adresi';
            document.getElementById('source-help').textContent = local ? 'İlk kamera genellikle 0 olur. Görüntü gelmezse 1, 2 gibi diğer cihaz numaralarını deneyin. USB ve dahili kameralar aynı cihaz listesini kullanır.' : 'Kameranızın tam RTSP veya HTTP görüntü akış adresini girin.';
        }
        async function addCamera() {
            const res = await fetch('/api/cameras', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:document.getElementById('camera-name').value,kind:document.getElementById('camera-kind').value,source:document.getElementById('camera-source').value})});
            const data = await res.json();
            if (!res.ok) return showToast(data.message || 'Kamera eklenemedi.');
            await loadCameras(); document.getElementById('camera-select').value = data.cameras[data.cameras.length-1].id;
            document.getElementById('camera-source').value = ''; showToast('Kamera kaydedildi. Bağlan düğmesiyle seçebilirsiniz.');
        }
        async function activateCamera() {
            const res = await fetch('/api/cameras/select', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:document.getElementById('camera-select').value})});
            const data = await res.json();
            if (!res.ok) return showToast(data.message || 'Kamera seçilemedi.');
            stopPreview(); clearSelectedFace(); document.getElementById('stream-img').src = '/stream?t=' + Date.now();
            document.getElementById('btn-record').classList.remove('active-rec'); document.getElementById('btn-record').innerText='🔴 Kayıt';
            showToast('Kameraya bağlanılıyor…');
        }
        loadCameras().catch(() => showToast('Kamera listesi alınamadı. Sayfayı yenileyin.'));

        let lastPlayedGreetTime = null;
        let selectedFaceBox = null;

        function showToast(msg) {
            const toast = document.getElementById('toast');
            toast.innerText = msg;
            toast.style.display = 'block';
            setTimeout(() => { toast.style.display = 'none'; }, 3500);
        }

        async function setMode(mode) {
            document.querySelectorAll('#btn-face, #btn-normal, #btn-motion').forEach(b => {
                b.classList.remove('active', 'active-purple');
            });
            const btn = document.getElementById('btn-' + mode);
            if (mode === 'face') btn.classList.add('active-purple');
            else btn.classList.add('active');
            
            await fetch('/api/set_mode', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({mode: mode})
            });
            showToast("Mod değiştirildi: " + mode.toUpperCase());
        }

        async function takeSnapshot() {
            const res = await fetch('/api/snapshot', { method: 'POST' });
            const data = await res.json();
            if (data.file) showToast("Fotoğraf Kaydedildi: " + data.file);
            else showToast(data.message || "Fotoğraf alınamadı. Kamera bağlantısını kontrol edin.");
        }

        async function toggleRecord() {
            const res = await fetch('/api/record', { method: 'POST' });
            const data = await res.json();
            if (data.status === 'error') return showToast(data.message);
            const btn = document.getElementById('btn-record');
            if (data.status === 'started') {
                btn.classList.add('active-rec');
                btn.innerText = '⏹ Kaydı Durdur';
                showToast("Kayıt Başladı: " + data.file);
            } else {
                btn.classList.remove('active-rec');
                btn.innerText = '🔴 Kayıt';
                showToast("Kayıt Kaydedildi: " + data.file);
            }
        }

        function isMatchingBox(boxA, boxB) {
            if (!boxA || !boxB) return false;
            const diff = Math.abs(boxA[0] - boxB[0]) + Math.abs(boxA[1] - boxB[1]);
            return diff < 80;
        }

        function renderDetectedFaces(faces) {
            const countEl = document.getElementById('detected-face-count');
            const badgeEl = document.getElementById('multi-face-badge');
            const stripEl = document.getElementById('faces-strip');
            
            countEl.innerText = faces.length;
            
            if (faces.length === 0) {
                badgeEl.style.display = 'none';
                stripEl.innerHTML = '<p style="font-size: 12px; color: var(--text-muted); padding: 4px;">Şu an kadrajda yüz algılanmıyor.</p>';
                if (selectedFaceBox !== null) clearSelectedFace();
                return;
            }
            
            if (faces.length > 1) {
                badgeEl.style.display = 'inline-block';
                badgeEl.innerText = '🚨 ' + faces.length + ' Yüz Algılandı (Akıllı Seçici Aktif)';
                badgeEl.className = 'multi-badge-alert';
            } else {
                badgeEl.style.display = 'none';
            }
            
            stripEl.innerHTML = faces.map((f, idx) => {
                const isSelected = selectedFaceBox && isMatchingBox(selectedFaceBox, f.box);
                const nameDisplay = f.name ? f.name : 'Yeni Misafir #' + (idx + 1);
                const tagClass = f.is_known ? 'tag-known' : 'tag-new';
                const tagText = f.is_known ? '✅ ' + f.name + ' (%' + f.score_pct + ')' : '✨ YENİ KİŞİ';
                const btnClass = f.is_known ? 'btn-angle' : 'btn-register-face';
                const btnText = f.is_known ? '📸 Açı Ekle' : '➕ Bu Kişiyi Kaydet';
                
                return `
                    <div class="face-card ${isSelected ? 'selected' : ''}" onclick="selectFaceCard(${idx}, ${JSON.stringify(f.box)}, ${arg(f.name || '')}, ${f.is_known})">
                        ${isSelected ? '<span class="tag-selected-badge">SEÇİLDİ</span>' : ''}
                        <img src="${f.crop_b64 || '/stream'}" class="face-thumb" alt="Yüz">
                        <div class="face-card-name" title="${esc(nameDisplay)}">${esc(nameDisplay)}</div>
                        <div class="face-card-tag ${tagClass}">${esc(tagText)}</div>
                        <button class="btn btn-sm ${btnClass}" style="width: 100%; font-size: 10px; padding: 3px 4px; justify-content: center;">
                            ${btnText}
                        </button>
                    </div>
                `;
            }).join('');
        }

        function selectFaceCard(idx, box, name, isKnown) {
            selectedFaceBox = box;
            const descEl = document.getElementById('selected-face-desc');
            const infoEl = document.getElementById('selected-face-info');
            
            if (isKnown) {
                document.getElementById('person-name').value = name;
                descEl.innerText = name + ' (Kayıtlı Kişi - Yeni Açı)';
                showToast(name + " seçildi. Yeni açı eklemek için 'Tek Açı Çek'e basın.");
            } else {
                document.getElementById('person-name').value = '';
                document.getElementById('person-name').focus();
                descEl.innerText = 'Yeni Misafir Yüz #' + (idx + 1);
                showToast("Yeni misafir yüzü seçildi! Lütfen adını yazıp 'Kaydet'e basın.");
            }
            infoEl.style.display = 'block';
        }

        function clearSelectedFace() {
            selectedFaceBox = null;
            document.getElementById('selected-face-info').style.display = 'none';
            showToast("Yüz seçimi temizlendi (Otomatik Akıllı Mod).");
        }

        async function registerSingleAngle() {
            const name = document.getElementById('person-name').value.trim();
            const gender = document.getElementById('person-gender').value;
            if (!name) {
                alert("Lütfen kişi adını yazın (örn: Hüseyin)");
                return;
            }
            showToast("Kameradan seçilen yüz taranıyor...");
            const res = await fetch('/api/register_face', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, gender: gender, box: selectedFaceBox})
            });
            const data = await res.json();
            if (data.success) {
                showToast(data.message);
                loadPeople();
            } else {
                alert(data.message);
            }
        }

        async function registerAuto3Angles() {
            const name = document.getElementById('person-name').value.trim();
            const gender = document.getElementById('person-gender').value;
            if (!name) {
                alert("Lütfen kişi adını yazın (örn: Hüseyin)");
                return;
            }

            alert("1. ADIM: Kameraya tam DÜZ (karşıdan) bakın ve Tamam'a basın.");
            showToast("1/3 Açı taranıyor (Karşıdan)...");
            let res = await fetch('/api/register_face', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, gender: gender, box: selectedFaceBox})
            });
            let data = await res.json();
            if (!data.success) {
                alert("1. Açı algılanamadı: " + data.message);
                return;
            }

            alert("2. ADIM: Şimdi başınızı HAFİF SOLA çevirin ve Tamam'a basın.");
            showToast("2/3 Açı taranıyor (Sol profil)...");
            res = await fetch('/api/register_face', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, gender: gender, box: selectedFaceBox})
            });
            data = await res.json();
            if (!data.success) {
                alert("2. Açı algılanamadı: " + data.message);
                return;
            }

            alert("3. ADIM: Son adım! Şimdi başınızı HAFİF SAĞA çevirin ve Tamam'a basın.");
            showToast("3/3 Açı taranıyor (Sağ profil)...");
            res = await fetch('/api/register_face', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, gender: gender, box: selectedFaceBox})
            });
            data = await res.json();
            if (!data.success) {
                alert("3. Açı algılanamadı: " + data.message);
                return;
            }

            showToast("🎉 TEBRİKLER! 3 farklı açı başarıyla kaydedildi!");
            document.getElementById('person-name').value = '';
            clearSelectedFace();
            loadPeople();
        }

        async function addAngleForPerson(name, gender) {
            showToast(name + " için yeni açı taranıyor...");
            const res = await fetch('/api/register_face', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name, gender: gender})
            });
            const data = await res.json();
            if (data.success) {
                showToast(data.message);
                loadPeople();
            } else {
                alert(data.message);
            }
        }

        async function resetPersonCooldown(name) {
            await fetch('/api/reset_cooldown', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name})
            });
            showToast(name + " için oturum sıfırlandı! Şimdi tekrar geldiğinde selamlayacak.");
            loadPeople();
        }

        async function resetAllCooldowns() {
            await fetch('/api/reset_cooldown', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({})
            });
            showToast("Tüm ziyaret oturumları sıfırlandı!");
            loadPeople();
        }

        async function deletePerson(name) {
            if (!confirm(name + " adlı kişiyi silmek istediğinizden emin misiniz?")) return;
            await fetch('/api/delete_person', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: name})
            });
            showToast(name + " silindi.");
            loadPeople();
        }

        function playGreeting(audioUrl) {
            const audio = new Audio(audioUrl);
            audio.play().catch(e => console.log("Audio autoplay prevented:", e));
        }

        async function loadPeople() {
            const res = await fetch('/api/people');
            const data = await res.json();
            document.getElementById('person-count').innerText = data.length;
            const container = document.getElementById('people-list');
            if (data.length === 0) {
                container.innerHTML = '<p style="font-size: 12px; color: var(--text-muted);">Henüz kayıtlı kişi yok.</p>';
                return;
            }
            container.innerHTML = data.map(p => `
                <div class="person-item">
                    <div class="person-header">
                        <span class="name">${esc(p.name)} ${esc(p.title)}</span>
                        <span class="${p.status_info.badge}">${esc(p.status_info.text)}</span>
                    </div>
                    <div class="person-info">
                        <span>🎯 Kayıtlı Açı: <strong>${p.angle_count} adet</strong></span>
                        <span>${esc(p.greeting)}</span>
                    </div>
                    <div class="person-actions">
                        <button class="btn btn-sm" style="background:#2563eb; color:#fff;" onclick="addAngleForPerson(${arg(p.name)}, ${arg(p.gender)})" title="Bu kişi için yeni bir yüz açısı ekle">➕ Açı Ekle</button>
                        <button class="btn btn-sm" onclick="resetPersonCooldown(${arg(p.name)})" title="Test için oturumu sıfırla (hemen tekrar selamlasın)">🔄 Sıfırla</button>
                        <button class="btn btn-sm" onclick="playGreeting(${arg('/audio/' + encodeURIComponent(p.audio_file))})">🔊 Dinle</button>
                        <button class="btn btn-sm btn-danger" onclick="deletePerson(${arg(p.name)})">🗑️</button>
                    </div>
                </div>
            `).join('');
        }

        loadPeople();

        setInterval(async () => {
            try {
                const res = await fetch('/api/status');
                const data = await res.json();
                document.getElementById('stat-fps').innerText = data.fps + ' FPS';
                document.getElementById('camera-label').textContent = data.camera;
                document.getElementById('camera-state').textContent = data.connected ? 'Bağlandı: ' + data.camera : 'Görüntü alınamıyor. Kamera bağlantısını ve cihaz numarasını kontrol edin.';
                document.getElementById('badge-text').textContent = data.connected ? 'CANLI YAYIN' : 'BAĞLANTI BEKLENİYOR';
                document.getElementById('stream-img').style.visibility = data.connected ? 'visible' : 'hidden';
                
                // Canlı algılanan yüzleri güncelle
                document.getElementById('audio-state').textContent = 'Hoparlör · ' + data.audio_state;
                if (data.detected_faces) {
                    renderDetectedFaces(data.detected_faces);
                }

                if (data.greet_event && data.greet_event.time !== lastPlayedGreetTime) {
                    lastPlayedGreetTime = data.greet_event.time;
                    showToast("🎉 Karşılama: " + data.greet_event.greeting);
                    if (data.browser_audio)
                        playGreeting(data.greet_event.audio_url);
                    loadPeople();
                }

                const list = document.getElementById('event-list');
                list.innerHTML = data.events.map(ev => {
                    let cls = 'event-item';
                    if (ev.text.includes('Karşılandı')) cls += ' greet';
                    else if (ev.text.includes('Hareket')) cls += ' motion';
                    return `<li class="${cls}"><span>${esc(ev.text)}</span><span class="event-time">${esc(ev.time)}</span></li>`;
                }).join('');
            } catch (e) {
                console.error(e);
            }
        }, 1500);
    </script>
</body>
</html>
"""

def generate_frames():
    while True:
        frame = None
        with cam_mgr.lock:
            if cam_mgr.processed_jpeg is not None:
                frame = cam_mgr.processed_jpeg if cam_mgr.fresh_frame() is not None else None
        if frame:
            yield (b'--frame\r\n'
                   b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
            time.sleep(0.03)
        else:
            time.sleep(0.05)

@app.route('/')
def index():
    return render_template_string(HTML_PAGE, csrf=session["csrf"])

@app.route('/stream')
def stream():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/api/status')
def api_status():
    greet = cam_mgr.face_engine.latest_greet_event
    if greet and not 0 <= time.time_ns() - greet["time"] < 5_000_000_000:
        greet = None
    # The local Windows player also handles requests via this PC's LAN address.
    local_player = (request.remote_addr in ("127.0.0.1", "::1") or
                    request.remote_addr == urlsplit(request.host_url).hostname)
    with cam_mgr.lock:
        faces_summary = []
        for idx, d in enumerate(cam_mgr.latest_detected_faces if cam_mgr.fresh_frame() is not None else []):
            faces_summary.append({
                "index": idx,
                "box": list(d["box"]),
                "label": d["label"],
                "name": d["name"],
                "is_known": d.get("is_known", False),
                "crop_b64": d.get("crop_b64", ""),
                "score_pct": int(d.get("score", 0) * 100)
            })
    return jsonify({
        "fps": cam_mgr.fps,
        "connected": cam_mgr.fresh_frame() is not None,
        "camera": cam_mgr.camera_ip,
        "mode": cam_mgr.mode,
        "is_recording": cam_mgr.is_recording,
        "events": cam_mgr.events[:15],
        "audio_state": getattr(cam_mgr.face_engine, "audio_state", "Hazır"),
        "browser_audio": not local_player,
        "greet_event": greet,
        "detected_faces": faces_summary
    })

@app.route('/api/people')
def api_people():
    people = []
    with cam_mgr.face_engine.lock:
        for name, info in cam_mgr.face_engine.known_faces.items():
            status_info = cam_mgr.face_engine.get_person_status(name)
            people.append({
                "name": info["name"],
                "gender": info["gender"],
                "title": info["title"],
                "greeting": info["greeting"],
                "audio_file": info["audio_file"],
                "angle_count": len(info.get("features", [])),
                "status_info": status_info
            })
    return jsonify(people)

@app.route('/api/register_face', methods=['POST'])
def api_register_face():
    data = request.get_json() or {}
    if not isinstance(data, dict):
        return jsonify(message="Geçersiz istek."), 400
    name = data.get("name", "")
    if not valid_name(name):
        return jsonify(success=False, message="Ad 1–80 harf, boşluk veya tire içermeli."), 400
    name = name.strip()
    gender = data.get("gender", "erkek")
    target_box = data.get("box")
    if gender not in ('erkek', 'kadin'):
        return jsonify(success=False, message="Geçersiz hitap seçimi."), 400
    if target_box is not None and (not isinstance(target_box, list) or len(target_box) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in target_box)):
        return jsonify(success=False, message="Geçersiz yüz seçimi."), 400
    
    if not name:
        return jsonify({"success": False, "message": "İsim boş olamaz"})
        
    generation = cam_mgr.generation
    if not cam_mgr.face_engine.prepare_audio(name, gender):
        return jsonify(success=False, message="Karşılama sesi üretilemedi. İnternet bağlantısını kontrol edin."), 503
    frame = None
    for _ in range(15):
        with cam_mgr.lock:
            if cam_mgr.fresh_frame() is not None:
                frame = cam_mgr.fresh_frame()
                break
        time.sleep(0.08)
        
    if frame is None:
        return jsonify({"success": False, "message": "Kameradan canlı kare alınamadı, lütfen 1 saniye sonra tekrar deneyin"})
        
    frame = cv2.resize(frame, (1280, int(frame.shape[0] * 1280 / frame.shape[1])))
    with cam_mgr.source_lock:
        if generation != cam_mgr.generation:
            return jsonify(success=False, message="Kamera değişti; yüzü yeniden seçin."), 409
        success, msg = cam_mgr.face_engine.register_or_add_angle(name, gender, frame, target_box=target_box)
    if success:
        cam_mgr.log_event(f"Yüz açısı kaydedildi: {name} ({gender.upper()})")
    return jsonify({"success": success, "message": msg})

@app.route('/api/reset_cooldown', methods=['POST'])
def api_reset_cooldown():
    data = request.get_json() or {}
    if not isinstance(data, dict):
        return jsonify(message="Geçersiz istek."), 400
    name = data.get("name")
    if name is not None and not valid_name(name):
        return jsonify(message="Geçersiz kişi adı."), 400
    cam_mgr.face_engine.reset_session(name)
    cam_mgr.log_event(f"Ziyaret oturumu sıfırlandı: {name or 'Tüm Kişiler'}")
    return jsonify({"status": "ok"})

@app.route('/api/delete_person', methods=['POST'])
def api_delete_person():
    data = request.get_json() or {}
    if not isinstance(data, dict):
        return jsonify(message="Geçersiz istek."), 400
    name = data.get("name", "")
    if not valid_name(name):
        return jsonify(message="Geçersiz kişi adı."), 400
    ok = cam_mgr.face_engine.delete_person(name)
    if ok:
        cam_mgr.log_event(f"Kişi silindi: {name}")
    return jsonify({"success": ok})

@app.route('/api/set_mode', methods=['POST'])
def api_set_mode():
    data = request.get_json() or {}
    if not isinstance(data, dict):
        return jsonify(message="Geçersiz istek."), 400
    mode = data.get("mode", "face")
    if mode not in ("face", "normal", "motion"):
        return jsonify(message="Geçersiz mod."), 400
    cam_mgr.set_mode(mode)
    return jsonify({"status": "ok", "mode": cam_mgr.mode})

@app.route('/api/snapshot', methods=['POST'])
def api_snapshot():
    fname = cam_mgr.capture_snapshot()
    if not fname:
        return jsonify(status="error", message="Güncel görüntü alınamadı veya fotoğraf yazılamadı."), 503
    return jsonify({"status": "ok", "file": fname})

@app.route('/api/record', methods=['POST'])
def api_record():
    res = cam_mgr.toggle_record()
    return jsonify(res)

@app.route('/audio/<path:filename>')
def serve_audio(filename):
    return send_from_directory(AUDIO_DIR, filename)

@app.route('/snapshots/<path:filename>')
def download_snapshot(filename):
    return send_from_directory(SNAPSHOT_DIR, filename)

@app.route('/recordings/<path:filename>')
def download_recording(filename):
    return send_from_directory(RECORDING_DIR, filename)

@app.get('/api/devices')
def devices():
    try:
        from cv2_enumerate_cameras import enumerate_cameras
        return jsonify([dict(index=c.index, name=c.name) for c in enumerate_cameras(cv2.CAP_DSHOW)
                        if 0 <= c.index <= 20])
    except (ImportError, RuntimeError, OSError):
        return jsonify([]), 503


@app.get('/api/preview/<camera_id>')
def secondary(camera_id):
    with cam_mgr.lock:
        camera = next((c for c in cam_mgr.store.data['cameras'] if c['id'] == camera_id), None)
        if not camera:
            return '', 404
        if camera['source'] == (cam_mgr.store.selected() or {}).get('source'):
            return '', 409
        data, status = preview.read(camera)
    return Response(data or b'', status=status, mimetype='image/jpeg', headers={'Cache-Control':'no-store'})


@app.route('/api/cameras', methods=['GET', 'POST'])
def cameras():
    try:
        with cam_mgr.lock:
            if request.method == 'POST':
                data = request.get_json()
                if not isinstance(data, dict):
                    raise ValueError('Geçersiz kamera bilgisi.')
                cam_mgr.store.add(data)
            return jsonify(cam_mgr.store.public())
    except ValueError as exc:
        return jsonify(message=str(exc)), 400

@app.route('/api/cameras/select', methods=['POST'])
def select_camera():
    try:
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError('Geçersiz kamera seçimi.')
        cam_mgr.select_camera(data.get('id'))
        return jsonify(success=True)
    except ValueError as exc:
        return jsonify(message=str(exc)), 400

if __name__ == '__main__':
    from bakim import exclusive
    panel_lock = exclusive()
    cam_mgr = CameraManager()
    print("==================================================================")
    print("   1. Kamera Akıllı Yüz Tanıma & Sesli Selamlama Merkezi")
    print("   Tarayıcınızdan Açın: http://localhost:5050")
    print("==================================================================")
    from waitress import create_server
    server = create_server(app, host='0.0.0.0', port=5050, threads=12)
    webbrowser.open('http://localhost:5050')
    server.run()
