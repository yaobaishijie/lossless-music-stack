"""Cover (iTunes) + lyrics (LRCLIB) fixer, reused from the previous sidecar.

fix_album(dir) only touches one album folder; fix_library(music_dir) scans all.
"""
import json, pathlib, re, time, urllib.request, urllib.parse
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import APIC
from mutagen.mp4 import MP4, MP4Cover

AUDIO = ('.flac', '.mp3', '.m4a')

def _get_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'LosslessMusicApp/1.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

def clean_title(name):
    t = re.sub(r'^\d+[\s._-]+', '', name)
    if ' - ' in t and len(t.split(' - ')[0]) < 30:
        t = re.sub(r'^[A-Za-z0-9 .&]+ - ', '', t)
    t = re.sub(r'\s*\((G\.E\.M\.重生版|Explicit|Clean|inst\.|Inst\.)\)', '', t)
    return t.replace('_', ' ').strip()

def track_tags(f):
    """Return (title, artist, album, has_cover, has_lyrics, audio_obj)."""
    f = pathlib.Path(f)
    if f.suffix.lower() == '.flac':
        audio = FLAC(f); tags = audio.tags or {}
        return ((tags.get('title') or [clean_title(f.stem)])[0],
                (tags.get('artist') or [f.parent.parent.name])[0],
                (tags.get('album') or [f.parent.name])[0],
                len(audio.pictures) > 0,
                bool(tags.get('lyrics') or tags.get('unsyncedlyrics')), audio)
    if f.suffix.lower() == '.mp3':
        audio = MP3(f); tags = audio.tags
        def g(k, d):
            v = tags.get(k) if tags else None
            return str(v.text[0]) if v and getattr(v, 'text', None) else d
        return (g('TIT2', clean_title(f.stem)), g('TPE1', f.parent.parent.name),
                g('TALB', f.parent.name),
                bool(tags and any(k.startswith('APIC') for k in tags.keys())),
                bool(tags and any(k.startswith('USLT') for k in tags.keys())), audio)
    audio = MP4(f); tags = audio.tags or {}
    return ((tags.get('\xa9nam') or [clean_title(f.stem)])[0],
            (tags.get('\xa9ART') or [f.parent.parent.name])[0],
            (tags.get('\xa9alb') or [f.parent.name])[0],
            'covr' in tags, '\xa9lyr' in tags, audio)

def _fetch_cover(artist, album, title):
    for q, ent in [(f"{artist} {album}", 'album'), (f"{artist} {title}", 'song')]:
        try:
            url = 'https://itunes.apple.com/search?' + urllib.parse.urlencode(
                {'term': q, 'entity': ent, 'limit': 3})
            res = _get_json(url).get('results', [])
            if res:
                art = res[0]['artworkUrl100'].replace('100x100', '1200x1200')
                req = urllib.request.Request(art, headers={'User-Agent': 'LosslessMusicApp/1.0'})
                return urllib.request.urlopen(req, timeout=30).read()
        except Exception:
            pass
        time.sleep(0.4)
    return b''

def _fetch_lyrics(artist, title):
    for q in [f"{artist} {title}", title]:
        try:
            url = 'https://lrclib.net/api/search?' + urllib.parse.urlencode({'q': q})
            res = _get_json(url)
            for key in ('syncedLyrics', 'plainLyrics'):
                for r in res[:5]:
                    if r.get(key):
                        return r[key]
        except Exception:
            pass
        time.sleep(0.4)
    return None

def fix_tracks(tracks, log=print):
    stats = {'cover_added': 0, 'lyrics_added': 0, 'cover_miss': 0, 'lyrics_miss': 0}
    cover_cache = {}
    for f in sorted(tracks):
        f = pathlib.Path(f)
        try:
            title, artist, album, has_cover, has_lyr, audio = track_tags(f)
        except Exception as e:
            log(f"TAG ERR {f} {e}"); continue
        folder_cover = any((f.parent / n).exists()
                           for n in ('cover.jpg', 'cover.png', 'folder.jpg', 'front.jpg'))
        if not has_cover and not folder_cover:
            key = (artist, album)
            if key not in cover_cache:
                cover_cache[key] = _fetch_cover(artist, album, title)
            data = cover_cache[key]
            if data:
                try:
                    (f.parent / 'cover.jpg').write_bytes(data)
                    if f.suffix.lower() == '.flac':
                        pic = Picture(); pic.type = 3; pic.mime = 'image/jpeg'; pic.data = data
                        audio.add_picture(pic); audio.save()
                    elif f.suffix.lower() == '.mp3':
                        if audio.tags is None: audio.add_tags()
                        audio.tags.add(APIC(encoding=3, mime='image/jpeg', type=3,
                                            desc='Cover', data=data)); audio.save()
                    else:
                        audio.tags['covr'] = [MP4Cover(data, imageformat=MP4Cover.FORMAT_JPEG)]
                        audio.save()
                    stats['cover_added'] += 1; log(f"COVER+ {artist} - {title}")
                except Exception as e:
                    stats['cover_miss'] += 1; log(f"COVER ERR {f.name} {e}")
            else:
                stats['cover_miss'] += 1
        lrc_path = f.with_suffix('.lrc')
        if not has_lyr and not lrc_path.exists():
            found = _fetch_lyrics(artist, title)
            if found:
                lrc_path.write_text(found, encoding='utf-8')
                stats['lyrics_added'] += 1; log(f"LYRICS+ {artist} - {title}")
            else:
                stats['lyrics_miss'] += 1
    return stats

def fix_album(album_dir, log=print):
    tracks = [f for f in pathlib.Path(album_dir).iterdir()
              if f.is_file() and f.suffix.lower() in AUDIO]
    return fix_tracks(tracks, log)

def fix_library(music_dir, log=print):
    tracks = [f for f in pathlib.Path(music_dir).rglob('*')
              if f.is_file() and f.suffix.lower() in AUDIO]
    log(f"fix_library: {len(tracks)} tracks")
    return fix_tracks(tracks, log)
