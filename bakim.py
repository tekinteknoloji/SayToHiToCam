"""Offline maintenance. Keep personal data under the local backups directory."""
import hashlib
import json
import math
import msvcrt
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PARTS = ('known_faces.json', 'known_faces', 'greetings_audio')


def exclusive(root=ROOT):
    folder = root / 'backups'
    folder.mkdir(exist_ok=True)
    handle = (folder / 'panel.lock').open('a+b')
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        raise SystemExit('Panel veya bakım aracı zaten açık. Önce kapatın.')
    return handle


def inventory(folder):
    files = {}
    for part in PARTS:
        path = folder / part
        if not path.exists():
            continue
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('Bağlantılar desteklenmiyor.')
        items = [path] if part == PARTS[0] else path.iterdir()
        for item in items:
            if item.is_symlink() or not item.is_file():
                raise ValueError('Beklenmeyen klasör veya bağlantı.')
            with item.open('rb') as stream:
                files[item.relative_to(folder).as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return files


def backup(root=ROOT):
    target = root / 'backups' / datetime.now().strftime('kisiler-%Y%m%d-%H%M%S-%f')
    target.mkdir(parents=True)
    files = inventory(root)
    for name in files:
        dest = target / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copy2(root / name, dest)
    if not files or inventory(target) != files or inventory(root) != files:
        raise ValueError('Yedek boş veya doğrulanamadı.')
    (target / 'manifest.json').write_text(json.dumps(files), encoding='utf8')
    return target


def restore(source, root=ROOT):
    if source.resolve().parent != (root / 'backups').resolve() or not source.name.startswith('kisiler-'):
        raise ValueError('Geçersiz yedek konumu.')
    expected = json.loads((source / 'manifest.json').read_text('utf8'))
    if inventory(source) != expected:
        raise ValueError('Yedek içeriği değişmiş.')
    data = json.loads((source / PARTS[0]).read_text('utf8'))
    if not isinstance(data, dict):
        raise ValueError('Geçersiz kayıt.')
    for name, row in data.items():
        audio = row['audio_file']
        if (row['name'] != name or Path(audio).name != audio or not audio.lower().endswith('.mp3')
                or not all(isinstance(row[k], str) for k in ('title','gender','greeting'))
                or not row.get('features')):
            raise ValueError('Geçersiz kişi bilgisi.')
        for vector in row['features']:
            values = vector[0] if len(vector) == 1 else vector
            if len(values) != 128 or not all(math.isfinite(x) for x in values):
                raise ValueError('Geçersiz yüz verisi.')
    if inventory(root):
        print('Önceki durum:', backup(root).name)
    stage = root / 'backups' / datetime.now().strftime('gecis-%Y%m%d-%H%M%S-%f')
    stage.mkdir()
    for name in inventory(source):
        dest = stage / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copy2(source / name, dest)
    if inventory(stage) != expected:
        raise ValueError('Kopya doğrulanamadı.')
    old = stage / 'onceki'
    old.mkdir()
    moved, installed = [], []
    try:
        for name in PARTS:
            if (root / name).exists():
                (root / name).rename(old / name)
                moved.append(name)
            if (stage / name).exists():
                (stage / name).rename(root / name)
                installed.append(name)
        if inventory(root) != expected:
            raise ValueError('Geri yükleme doğrulanamadı.')
    except Exception:
        for name in reversed(installed):
            (root / name).rename(stage / name)
        for name in reversed(moved):
            (old / name).rename(root / name)
        raise
    # Previous files are already preserved by the verified backup.
    shutil.rmtree(stage)


def startup(enable, folder=None):
    from win32com.client import Dispatch
    shell = Dispatch('WScript.Shell')
    link = Path(folder or shell.SpecialFolders('Startup')) / 'SayToHiToCam.lnk'
    if link.exists():
        shortcut = shell.CreateShortcut(str(link))
        if Path(shortcut.TargetPath) != Path(sys.executable) or shortcut.Arguments != '"'+str(ROOT / 'dashboard.py')+'"':
            raise ValueError('Aynı adlı başka bir kısayol var.')
    if enable:
        shortcut = shell.CreateShortcut(str(link))
        shortcut.TargetPath = sys.executable
        shortcut.Arguments = '"'+str(ROOT / 'dashboard.py')+'"'
        shortcut.WorkingDirectory = str(ROOT)
        shortcut.WindowStyle = 7
        shortcut.Save()
    else:
        link.unlink(missing_ok=True)
    if link.exists() != enable:
        raise OSError('Kısayol doğrulanamadı.')


def main():
    choice = input('1 Yedekle | 2 Geri yükle | 3 Oturum açınca başlat | 4 Otomatik başlatmayı kaldır > ')
    if choice in ('3', '4'):
        startup(choice == '3')
    elif choice in ('1','2'):
        with exclusive():
            if choice == '1':
                print(backup())
            else:
                items = sorted((ROOT / 'backups').glob('kisiler-*/manifest.json'), reverse=True)
                for i, item in enumerate(items, 1):
                    print(i, item.parent.name)
                if not items:
                    raise ValueError('Yedek bulunamadı.')
                number = int(input('Yedek numarası > '))
                if not 1 <= number <= len(items) or input('Mevcut kayıtları değiştirmek için ONAY yazın > ') != 'ONAY':
                    return
                restore(items[number-1].parent)
    else:
        return
    print('Tamamlandı.')


if __name__ == '__main__':
    main()
