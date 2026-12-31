import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import app_support
import dashboard
import face_engine


@pytest.fixture
def manager(tmp_path, monkeypatch):
    engine = SimpleNamespace(lock=threading.Lock(), active_tracks={}, consecutive_counter={},
                             latest_greet_event=None, known_faces={}, prepare_audio=Mock(return_value=True), process_frame=Mock(return_value=[]))
    mgr = dashboard.CameraManager(False, engine, app_support.CameraStore(tmp_path / 'cameras.json'))
    monkeypatch.setattr(dashboard, 'cam_mgr', mgr)
    return mgr


@pytest.fixture
def client(manager):
    dashboard.app.config['TESTING'] = True
    client = dashboard.app.test_client()
    with client.session_transaction() as session:
        session.update(authorized=True, csrf='test-csrf')
    client.environ_base['HTTP_X_CSRF_TOKEN'] = 'test-csrf'
    return client


def test_local_access_and_csrf(manager, client):
    local = dashboard.app.test_client()
    assert local.get('/').status_code == 200
    assert local.get('/api/people').status_code == 200
    assert local.post('/api/delete_person', json={'name': 'Test'}).status_code == 403
    assert client.post('/api/set_mode', json={'mode': 'normal'}, headers={'X-CSRF-Token': 'bad'}).status_code == 403
    assert client.get('/', headers={'Host': 'evil.example'}).status_code == 403
    assert client.get('/', environ_overrides={'REMOTE_ADDR': '192.168.1.2'}).status_code == 200
    assert client.get('/', base_url='http://192.168.0.50:5050', environ_overrides={'REMOTE_ADDR': '192.168.0.25'}).status_code == 200
    assert client.get('/', environ_overrides={'REMOTE_ADDR': '8.8.8.8'}).status_code == 403
    assert local.get('/login').status_code == 302


@pytest.mark.parametrize('kind,source', [('ip', 'rtsp://user:secret@192.168.1.2/live'), ('usb', 1), ('integrated', 0)])
def test_camera_add_select_and_persist(client, manager, kind, source):
    response = client.post('/api/cameras', json=dict(name='Test kamera', kind=kind, source=source))
    assert response.status_code == 200
    assert 'source' not in response.json['cameras'][0]
    assert 'secret' not in response.get_data(as_text=True)
    camera_id = response.json['cameras'][0]['id']
    manager.latest_raw_frame = np.zeros((10, 10, 3), np.uint8)
    assert client.post('/api/cameras/select', json={'id': camera_id}).status_code == 200
    assert manager.latest_raw_frame is None
    assert app_support.CameraStore(manager.store.path).selected()['source'] == source


@pytest.mark.parametrize('data', [dict(name='x', kind='usb', source=-1), dict(name='x', kind='ip', source='file:///secret'), dict(name='x', kind='other', source=0)])
def test_invalid_camera(client, data):
    assert client.post('/api/cameras', json=data).status_code == 400


def test_stale_frame_and_duplicate_not_processed(manager):
    manager.latest_raw_frame = np.zeros((120, 160, 3), np.uint8)
    manager.frame_id = 1
    manager.frame_time = time.monotonic() - 3
    assert manager.fresh_frame() is None
    assert manager.capture_snapshot() is None
    assert manager.toggle_record()['status'] == 'error'
    manager.frame_time = time.monotonic()
    thread = threading.Thread(target=manager._process_loop)
    thread.start()
    deadline = time.monotonic() + 3
    while not manager.face_engine.process_frame.called and time.monotonic() < deadline:
        time.sleep(.01)
    time.sleep(.1)
    manager.running = False
    thread.join(timeout=3)
    assert manager.face_engine.process_frame.call_count == 1


def test_register_coordinates(client, manager):
    manager.latest_raw_frame = np.zeros((1080, 1920, 3), np.uint8)
    manager.frame_time = time.monotonic()
    manager.face_engine.register_or_add_angle = Mock(return_value=(True, 'ok'))
    box = [100, 100, 80, 80]
    result = client.post('/api/register_face', json={'name': 'Deneme', 'gender': 'erkek', 'box': box})
    assert result.json['success']
    args, kwargs = manager.face_engine.register_or_add_angle.call_args
    assert args[2].shape == (720, 1280, 3)
    assert kwargs['target_box'] == box


@pytest.mark.parametrize('name', ['../escape', '<img onerror=alert(1)>', "x');alert(1);//", [], ''])
def test_unsafe_names_rejected(client, name):
    assert client.post('/api/register_face', json={'name': name}).status_code == 400


def test_atomic_write_preserves_original(tmp_path, monkeypatch):
    path = tmp_path / 'data.json'
    app_support.atomic_json(path, {'original': True})
    def fail(*args):
        raise OSError('simulated failure')
    monkeypatch.setattr(app_support.os, 'replace', fail)
    with pytest.raises(OSError):
        app_support.atomic_json(path, {'new': True})
    assert json.loads(path.read_text()) == {'original': True}
    assert not list(tmp_path.glob('*.tmp'))


def test_tts_failure_does_not_register(tmp_path, monkeypatch):
    engine = face_engine.FaceGreetingEngine.__new__(face_engine.FaceGreetingEngine)
    engine.lock = threading.Lock()
    engine.audio_lock = threading.Lock()
    engine.database_error = False
    engine.known_faces = {}
    engine.generate_audio = Mock(return_value=False)
    monkeypatch.setattr(face_engine, 'AUDIO_DIR', str(tmp_path))
    ok, message = engine.register_or_add_angle('Deneme', 'erkek', np.zeros((10, 10, 3), np.uint8))
    assert not ok
    assert not engine.known_faces


def test_corrupt_database_blocks_save(tmp_path, monkeypatch):
    path = tmp_path / 'db.json'
    path.write_text('{broken')
    monkeypatch.setattr(face_engine, 'DB_PATH', str(path))
    engine = face_engine.FaceGreetingEngine.__new__(face_engine.FaceGreetingEngine)
    engine.known_faces = {}
    engine.database_error = False
    engine.load_database()
    with pytest.raises(RuntimeError):
        engine.save_database()
    assert path.read_text() == '{broken'


def test_recording_dimensions_and_failure(manager, monkeypatch, tmp_path):
    manager.latest_raw_frame = np.zeros((480, 640, 3), np.uint8)
    manager.frame_time = time.monotonic()
    manager.frame_size = (1280, 960)
    monkeypatch.setattr(dashboard, 'RECORDING_DIR', str(tmp_path))
    writer = Mock()
    writer.isOpened.return_value = True
    factory = Mock(return_value=writer)
    monkeypatch.setattr(dashboard.cv2, 'VideoWriter', factory)
    assert manager.toggle_record()['status'] == 'started'
    assert factory.call_args.args[-1] == (1280, 960)
    assert manager.toggle_record()['status'] == 'stopped'
    writer.release.assert_called_once()
    writer.isOpened.return_value = False
    assert manager.toggle_record()['status'] == 'error'
    assert not manager.is_recording


def test_real_models():
    import cv2
    detector = cv2.FaceDetectorYN.create(str(app_support.ROOT / 'face_detection_yunet.onnx'), '', (320, 320), .6)
    recognizer = cv2.FaceRecognizerSF.create(str(app_support.ROOT / 'face_recognition_sface.onnx'), '')
    assert detector.detect(np.zeros((320, 320, 3), np.uint8))[1] is None
    assert recognizer is not None


def test_panel_renders(client, tmp_path):
    response = client.get('/')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'USB kamera' in html and 'Dahili kamera' in html
    assert '{{ csrf' not in html
    import re, subprocess, shutil
    if shutil.which('node'):
        script = tmp_path / 'panel.js'
        script.write_text(re.search(r'<script>(.*?)</script>', html, re.S).group(1), encoding='utf-8')
        subprocess.run(['node', '--check', str(script)], check=True, capture_output=True)


def test_reopen_after_dropout(manager, monkeypatch):
    camera_id = manager.store.add(dict(name='Test', kind='usb', source=0))
    manager.select_camera(camera_id)
    broken, live = Mock(), Mock()
    broken.read.return_value = False, None
    def recover():
        manager.running = False
        return True, np.ones((10, 10, 3), np.uint8)
    live.read.side_effect = recover
    manager.face_engine.consecutive_counter['Test'] = 2
    monkeypatch.setattr(dashboard, 'open_camera', Mock(side_effect=[broken, live]))
    manager._capture_loop()
    broken.release.assert_called_once()
    assert manager.frame_id == 1 and manager.fresh_frame() is not None
    assert not manager.face_engine.consecutive_counter


def test_secondary(client, manager, monkeypatch):
    first, second = [manager.store.add(dict(name=str(i), kind='usb', source=i)) for i in range(2)]
    manager.select_camera(first)
    assert client.get('/api/preview/'+first).status_code == 409
    cap = Mock()
    cap.read.side_effect = lambda: (time.sleep(.01) or True, np.zeros((10,10,3), np.uint8))
    monkeypatch.setattr(dashboard, 'open_camera', lambda c: cap)
    preview = dashboard.Preview()
    monkeypatch.setattr(dashboard, 'preview', preview)
    try:
        for _ in range(50):
            r = client.get('/api/preview/'+second)
            if r.status_code == 200:
                break
            time.sleep(.02)
        assert r.data.startswith(bytes([255,216]))
        assert manager.store.selected()['id'] == first
    finally:
        preview.stop()
        for _ in range(50):
            if cap.release.called:
                break
            time.sleep(.02)
    cap.release.assert_called_once()


def test_backup_restore(tmp_path):
    import bakim
    db = tmp_path / 'known_faces.json'
    db.write_text('{}')
    audio = tmp_path / 'greetings_audio'
    audio.mkdir()
    (audio / 'demo.mp3').write_bytes(b'demo')
    with bakim.exclusive(tmp_path):
        with pytest.raises(SystemExit):
            bakim.exclusive(tmp_path)
        saved = bakim.backup(tmp_path)
        db.write_text('broken')
        (audio / 'demo.mp3').unlink()
        bakim.restore(saved, tmp_path)
        assert db.read_text() == '{}'
        assert (audio / 'demo.mp3').read_bytes() == b'demo'
        (saved / 'known_faces.json').write_text('changed')
        with pytest.raises(ValueError):
            bakim.restore(saved, tmp_path)
        assert db.read_text() == '{}'


def test_greeting_requires_real_matches(monkeypatch, tmp_path):
    monkeypatch.setattr(face_engine, 'DB_PATH', tmp_path / 'missing.json')
    e = face_engine.FaceGreetingEngine()
    e.known_faces = {'Test':dict(name='Test', title='Bey', features=[np.ones((1,128))],
                                  greeting='Merhaba', audio_file='demo.mp3')}
    e.detector = Mock()
    e.detector.detect.return_value = None, np.array([[10,10,80,80]+[0]*11])
    e.recognizer = Mock()
    e.play_audio_local = Mock()
    frame = np.zeros((320,640,3), np.uint8)
    for t, score, count in [(1,.9,0),(2,.2,0),(3,.9,0),(4,.9,0),(5,.9,1),
                            (6,.9,1),(1205,.9,1),(2405,.9,1),(2406,.9,1),(2407,.9,2)]:
        monkeypatch.setattr(face_engine.time, 'time', lambda: t)
        e.recognizer.match.return_value = score
        result = e.process_frame(frame)
        assert result[0]['is_known'] == (score > .6)
        assert e.play_audio_local.call_count == count


def test_startup_shortcut_in_isolated_directory(tmp_path):
    import bakim
    bakim.startup(True, tmp_path)
    assert (tmp_path / 'SayToHiToCam.lnk').is_file()
    bakim.startup(False, tmp_path)
    assert not (tmp_path / 'SayToHiToCam.lnk').exists()



def test_media_roundtrip(manager, client, tmp_path, monkeypatch):
    import cv2
    monkeypatch.setattr(dashboard, 'SNAPSHOT_DIR', str(tmp_path))
    monkeypatch.setattr(dashboard, 'RECORDING_DIR', str(tmp_path))
    assert client.post('/api/snapshot').status_code == 503
    manager.set_mode('normal')
    def publish(value):
        with manager.lock:
            manager.latest_raw_frame = np.full((180,320,3), value, np.uint8)
            manager.frame_time = time.monotonic()
            manager.frame_id += 1
    publish(35)
    manager.process_thread.start()
    try:
        for _ in range(60):
            if manager.frame_size:
                break
            time.sleep(.02)
        photo = client.post('/api/snapshot').get_json()
        assert cv2.imread(str(tmp_path / photo['file'])).shape == (180,320,3)
        result = client.post('/api/record').get_json()
        assert result['status'] == 'started'
        for i in range(10):
            publish(10*i)
            time.sleep(.06)
        client.post('/api/record')
        reader = cv2.VideoCapture(str(tmp_path / result['file']))
        try:
            assert reader.read()[0]
            assert reader.get(cv2.CAP_PROP_FRAME_COUNT) >= 2
        finally:
            reader.release()
    finally:
        manager.running = False
        manager.process_thread.join(3)


def test_unknown_evaluation_ignores_unusable_frames(tmp_path):
    import cv2
    from yanlis_eslesme import evaluate
    for n in range(4):
        cv2.imwrite(str(tmp_path / f'{n}.jpg'), np.zeros((32,32,3), np.uint8))
    e = Mock()
    e.process_frame.side_effect = [[],[{},{}],[dict(is_known=True)],[dict(is_known=False)]]
    assert evaluate(e, tmp_path) == (2,1,2)



def test_greeting_freshness_and_local_audio(client, manager):
    event = dict(time=time.time_ns(), greeting='Merhaba')
    manager.face_engine.latest_greet_event = event
    url = 'http://192.168.1.10'
    def status(ip):
        return client.get('/api/status', base_url=url, environ_overrides={'REMOTE_ADDR': ip}).get_json()
    assert not status('192.168.1.10')['browser_audio']
    assert status('192.168.1.11')['browser_audio']
    assert status('192.168.1.11')['greet_event'] == event
    event['time'] -= 6_000_000_000
    assert status('192.168.1.11')['greet_event'] is None
