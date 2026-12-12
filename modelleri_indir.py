"""Download public OpenCV models; never read or upload local person data."""
import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVISION = '48b10fa505aeb51fbd127fc60a5c660040e823b7'
BASE = f'https://media.githubusercontent.com/media/opencv/opencv_zoo/{REVISION}/models'
MODELS = (
    ('face_detection_yunet.onnx', 'face_detection_yunet/face_detection_yunet_2023mar.onnx',
     '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
    ('face_recognition_sface.onnx', 'face_recognition_sface/face_recognition_sface_2021dec.onnx',
     '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
)


def download_models(root=ROOT):
    for name, remote, expected in MODELS:
        destination = root / name
        if destination.exists():
            if hashlib.sha256(destination.read_bytes()).hexdigest() == expected:
                print(f'Dogrulandi: {name}')
                continue
            raise RuntimeError(f'Mevcut modelin ozeti farkli: {name}. Dosya otomatik degistirilmedi.')
        fd, temporary = tempfile.mkstemp(dir=root, suffix='.download')
        try:
            digest = hashlib.sha256()
            with os.fdopen(fd, 'wb') as target:
                with urllib.request.urlopen(f'{BASE}/{remote}', timeout=60) as source:
                    while chunk := source.read(1024 * 1024):
                        digest.update(chunk)
                        target.write(chunk)
            if digest.hexdigest() != expected:
                raise RuntimeError(f'Model dogrulanamadi: {name}')
            os.replace(temporary, destination)
            print(f'Indirildi ve dogrulandi: {name}')
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


if __name__ == '__main__':
    download_models()
