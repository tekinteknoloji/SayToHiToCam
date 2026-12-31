"""Evaluate a user-labelled folder of unknown people locally, one trial per file."""
import argparse
import contextlib
import io
from pathlib import Path

import cv2
import numpy as np
from face_engine import FaceGreetingEngine


def evaluate(engine, folder):
    tested = skipped = matched = 0
    for path in folder.iterdir():
        if path.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.bmp') or not path.is_file():
            continue
        try:
            frame = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), 1)
        except (OSError, cv2.error):
            frame = None
        if frame is None:
            skipped += 1
            continue
        engine.reset_session()
        faces = engine.process_frame(frame)
        if len(faces) != 1:
            skipped += 1
            continue
        tested += 1
        matched += int(faces[0]['is_known'])
    return tested, matched, skipped


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder', type=Path)
    folder = parser.parse_args().folder.resolve()
    with contextlib.redirect_stdout(io.StringIO()):
        engine = FaceGreetingEngine()
        if not engine.known_faces or engine.database_error:
            raise SystemExit('Geçerli kayıt bulunamadı.')
        engine.play_audio_local = lambda path: None
        tested, matched, skipped = evaluate(engine, folder)
    print('Tek yüz:', tested, 'Eşleşen:', matched, 'Atlanan:', skipped)
    if tested:
        print(f'Etiketler doğruysa görüntü başına yanlış eşleşme: %{100*matched/tested:.2f}')
