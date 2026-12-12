import json
import os
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent


def atomic_json(path, data):
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def valid_name(name):
    return isinstance(name, str) and 1 <= len(name.strip()) <= 80 and all(
        c.isalpha() or c in ' -' for c in name.strip())


class CameraStore:
    def __init__(self, path=None):
        self.path = Path(path or ROOT / 'cameras.local.json')
        self.data = json.loads(self.path.read_text('utf-8')) if self.path.exists() else {'active': None, 'cameras': []}

    def public(self):
        return {'active': self.data['active'], 'cameras': [
            {k: c[k] for k in ('id', 'name', 'kind')} for c in self.data['cameras']]}

    def selected(self):
        return next((c.copy() for c in self.data['cameras'] if c['id'] == self.data['active']), None)

    def add(self, data):
        name, kind = data.get('name'), data.get('kind')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            raise ValueError('Kamera adı 1–80 karakter olmalı.')
        if kind == 'ip':
            source = data.get('source', '')
            if not isinstance(source, str):
                raise ValueError('Kamera adresi geçersiz.')
            parsed = urlsplit(source)
            if parsed.scheme not in ('rtsp', 'rtsps', 'http', 'https') or not parsed.hostname:
                raise ValueError('Tam RTSP veya HTTP kamera akış adresini yazın.')
        elif kind in ('usb', 'integrated'):
            source = data.get('source')
            if isinstance(source, bool) or not str(source).isdigit() or not 0 <= int(source) <= 20:
                raise ValueError('Cihaz numarası 0–20 arasında olmalı.')
            source = int(source)
        else:
            raise ValueError('Kamera türü geçersiz.')
        camera = dict(id=uuid.uuid4().hex, name=name.strip(), kind=kind, source=source)
        updated = dict(self.data, cameras=self.data['cameras'] + [camera])
        atomic_json(self.path, updated)
        self.data = updated
        return camera['id']

    def select(self, camera_id):
        if not any(c['id'] == camera_id for c in self.data['cameras']):
            raise ValueError('Kamera bulunamadı.')
        updated = dict(self.data, active=camera_id)
        atomic_json(self.path, updated)
        self.data = updated
