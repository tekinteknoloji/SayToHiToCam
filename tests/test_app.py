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
