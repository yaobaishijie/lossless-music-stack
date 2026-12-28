import json, pathlib, re, time, urllib.request, urllib.parse
from mutagen.flac import FLAC, Picture
from mutagen.mp3 import MP3
from mutagen.id3 import APIC, USLT
from mutagen.mp4 import MP4, MP4Cover

import os
M = pathlib.Path(os.environ.get('MUSIC_DIR','/music'))
LOG = pathlib.Path(os.environ.get('FIX_LOG','/tmp/fix-meta.log'))
def log(m):
    with open(LOG,'a') as f: f.write(f"{time.strftime('%F %T')} {m}\n")
    print(m, flush=True)

def get_json(url):
    req = urllib.request.Request(url, headers={'User-Agent':'MuseMusicFix/1.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())

def clean_title(name):
    t = re.sub(r'^\d+[\s._-]+','',name)
    t = re.sub(r'^[A-Za-z0-9 .&]+ - ','',t) if ' - ' in t and len(t.split(' - ')[0])<30 else t
    t = re.sub(r'\s*\((G\.E\.M\.重生版|Explicit|Clean|inst\.|Inst\.)\)','',t)
    t = t.replace('_',' ').strip()
    return t

tracks=[]
for f in M.rglob('*'):
    if f.is_file() and f.suffix.lower() in ('.flac','.mp3','.m4a'):
        tracks.append(f)
log(f"total tracks {len(tracks)}")

cover_ok=cover_added=cover_fail=0
lyr_ok=lyr_added=lyr_fail=0
album_cover_cache={}

for f in sorted(tracks):
    try:
        if f.suffix.lower()=='.flac':
            audio=FLAC(f); tags=audio.tags or {}
            title=(tags.get('title') or [clean_title(f.stem)])[0]
            artist=(tags.get('artist') or [f.parent.parent.name])[0]
            album=(tags.get('album') or [f.parent.name])[0]
            has_cover=len(audio.pictures)>0
            has_lyr=bool(tags.get('lyrics') or tags.get('unsyncedlyrics'))
        elif f.suffix.lower()=='.mp3':
            audio=MP3(f); tags=audio.tags
            def g(k,default):
                v=tags.get(k) if tags else None
                return str(v.text[0]) if v and getattr(v,'text',None) else default
            title=g('TIT2',clean_title(f.stem)); artist=g('TPE1',f.parent.parent.name); album=g('TALB',f.parent.name)
            has_cover=bool(tags and any(k.startswith('APIC') for k in tags.keys()))
            has_lyr=bool(tags and any(k.startswith('USLT') for k in tags.keys()))
        else:
            audio=MP4(f); tags=audio.tags or {}
            title=(tags.get('\xa9nam') or [clean_title(f.stem)])[0]
            artist=(tags.get('\xa9ART') or [f.parent.parent.name])[0]
            album=(tags.get('\xa9alb') or [f.parent.name])[0]
            has_cover='covr' in tags; has_lyr='\xa9lyr' in tags
    except Exception as e:
        log(f"TAG ERR {f} {e}"); continue

    folder_cover = any((f.parent/n).exists() for n in ('cover.jpg','cover.png','folder.jpg','front.jpg'))
    # ---- cover ----
    if has_cover or folder_cover:
        cover_ok+=1
    else:
        key=(artist,album)
        data=album_cover_cache.get(key)
        if data is None:
            data=b''
            for q,ent in [(f"{artist} {album}",'album'),(f"{artist} {title}",'song')]:
                try:
                    url='https://itunes.apple.com/search?'+urllib.parse.urlencode({'term':q,'entity':ent,'limit':3})
                    res=get_json(url).get('results',[])
                    if res:
                        art=res[0]['artworkUrl100'].replace('100x100','1200x1200')
                        req=urllib.request.Request(art,headers={'User-Agent':'MuseMusicFix/1.0'})
                        data=urllib.request.urlopen(req,timeout=30).read()
                        break
                except Exception:
                    pass
                time.sleep(0.4)
            album_cover_cache[key]=data
        if data:
            try:
                (f.parent/'cover.jpg').write_bytes(data)
                if f.suffix.lower()=='.flac':
                    pic=Picture(); pic.type=3; pic.mime='image/jpeg'; pic.data=data
                    audio.add_picture(pic); audio.save()
                elif f.suffix.lower()=='.mp3':
                    if audio.tags is None: audio.add_tags()
                    audio.tags.add(APIC(encoding=3,mime='image/jpeg',type=3,desc='Cover',data=data)); audio.save()
                else:
                    audio.tags['covr']=[MP4Cover(data,imageformat=MP4Cover.FORMAT_JPEG)]; audio.save()
                cover_added+=1; log(f"COVER+ {artist} - {title}")
            except Exception as e:
                cover_fail+=1; log(f"COVER ERR {f.name} {e}")
        else:
            cover_fail+=1; log(f"COVER MISS {artist} - {title} ({album})")

    # ---- lyrics ----
    lrc_path=f.with_suffix('.lrc')
    if has_lyr or lrc_path.exists():
        lyr_ok+=1
    else:
        found=None
        for q in [f"{artist} {title}", title]:
            try:
                url='https://lrclib.net/api/search?'+urllib.parse.urlencode({'q':q})
                res=get_json(url)
                for r in res[:5]:
                    if r.get('syncedLyrics'):
                        found=r['syncedLyrics']; break
                if not found:
                    for r in res[:5]:
                        if r.get('plainLyrics'):
                            found=r['plainLyrics']; break
                if found: break
            except Exception:
                pass
            time.sleep(0.4)
        if found:
            lrc_path.write_text(found,encoding='utf-8')
            lyr_added+=1; log(f"LYRICS+ {artist} - {title}")
        else:
            lyr_fail+=1; log(f"LYRICS MISS {artist} - {title}")

log(f"DONE cover ok={cover_ok} added={cover_added} miss={cover_fail} | lyrics ok={lyr_ok} added={lyr_added} miss={lyr_fail}")
