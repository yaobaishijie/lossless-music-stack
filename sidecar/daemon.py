"""Music stack sidecar: auto-import completed downloads + cover/lyrics fix loop.

Watches /downloads for album folders whose audio files stopped changing,
reads tags, moves them to /music/<Artist>/<Album>/, then periodically
runs fix_meta to fill missing covers (iTunes) and lyrics (LRCLIB).
"""
import os, pathlib, shutil, subprocess, time
from mutagen.flac import FLAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4

DL = pathlib.Path(os.environ.get('DOWNLOADS_DIR', '/downloads'))
MUSIC = pathlib.Path(os.environ.get('MUSIC_DIR', '/music'))
AUDIO = ('.flac', '.mp3', '.m4a', '.wav', '.ape', '.ogg')
STABLE_SECS = int(os.environ.get('STABLE_SECS', '120'))
FIX_INTERVAL = int(os.environ.get('FIX_INTERVAL_SECS', '86400'))

def log(m): print(f"{time.strftime('%F %T')} {m}", flush=True)

def tags_of(f):
    try:
        if f.suffix.lower() == '.flac':
            t = FLAC(f).tags or {}
            return (t.get('artist') or ['Unknown Artist'])[0], (t.get('album') or [f.parent.name])[0]
        if f.suffix.lower() == '.mp3':
            t = MP3(f).tags
            def g(k, d):
                v = t.get(k) if t else None
                return str(v.text[0]) if v and getattr(v, 'text', None) else d
            return g('TPE1', 'Unknown Artist'), g('TALB', f.parent.name)
        t = MP4(f).tags or {}
        return (t.get('\xa9ART') or ['Unknown Artist'])[0], (t.get('\xa9alb') or [f.parent.name])[0]
    except Exception:
        return 'Unknown Artist', f.parent.name

def safe(name):
    return ''.join(c if c not in '/\\:*?"<>|' else '_' for c in name).strip() or 'Unknown'

def import_ready():
    now = time.time()
    folders = {}
    for f in DL.rglob('*'):
        if f.is_file() and f.suffix.lower() in AUDIO:
            folders.setdefault(f.parent, []).append(f)
    for folder, files in folders.items():
        if folder == DL:
            continue
        newest = max(f.stat().st_mtime for f in files)
        if now - newest < STABLE_SECS:
            continue
        artist, album = tags_of(sorted(files)[0])
        dest = MUSIC / safe(artist) / safe(album)
        dest.mkdir(parents=True, exist_ok=True)
        moved = 0
        for f in list(folder.iterdir()):
            if f.is_file() and f.suffix.lower() in AUDIO + ('.lrc', '.jpg', '.png'):
                target = dest / f.name
                if f.suffix.lower() in ('.jpg', '.png') and not (dest / 'cover.jpg').exists():
                    target = dest / 'cover.jpg'
                if target.exists():
                    f.unlink()
                else:
                    shutil.move(str(f), target)
                moved += 1
        log(f"IMPORT {artist} / {album}: {moved} files -> {dest}")
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass

def main():
    log(f"sidecar up: downloads={DL} music={MUSIC}")
    last_fix = 0
    while True:
        try:
            import_ready()
        except Exception as e:
            log(f"import error: {e}")
        if time.time() - last_fix >= FIX_INTERVAL:
            last_fix = time.time()
            log("running cover/lyrics fix")
            try:
                subprocess.run(['python3', '/app/fix_meta.py'], timeout=3600)
            except Exception as e:
                log(f"fix error: {e}")
        time.sleep(30)

if __name__ == '__main__':
    main()
