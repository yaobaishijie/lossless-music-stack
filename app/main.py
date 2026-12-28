"""Lightweight lossless music app: Soulseek (aioslsk) search/download +
auto-archive + cover/lyrics fix + mobile web UI. Navidrome stays the player
backend; this app replaces Lidarr + slskd + Soularr + sidecar.

Stdlib HTTP server + asyncio Soulseek client in one process, no web framework.
"""
import asyncio, hashlib, hmac, json, mimetypes, os, pathlib, re, secrets, shutil
import threading, time, urllib.parse, urllib.request, uuid
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fix_meta

MUSIC_DIR = pathlib.Path(os.environ.get('MUSIC_DIR', '/music'))
DOWNLOAD_DIR = pathlib.Path(os.environ.get('DOWNLOAD_DIR', '/downloads'))
DATA_DIR = pathlib.Path(os.environ.get('DATA_DIR', '/data'))
PORT = int(os.environ.get('PORT', '8687'))
SLSK_USER = os.environ.get('SOULSEEK_USERNAME', '')
SLSK_PASS = os.environ.get('SOULSEEK_PASSWORD', '')
SLSK_PORT = int(os.environ.get('SLSK_LISTEN_PORT', '50302'))
WEB_USER = os.environ.get('WEB_USERNAME', 'allen')
WEB_PASS = os.environ.get('WEB_PASSWORD', '')
NAVIDROME_URL = os.environ.get('NAVIDROME_URL', 'http://navidrome:4533').rstrip('/')
NAVIDROME_USER = os.environ.get('NAVIDROME_USERNAME', '')
NAVIDROME_PASS = os.environ.get('NAVIDROME_PASSWORD', '')
SEARCH_WAIT = int(os.environ.get('SEARCH_WAIT_SECS', '22'))
AUDIO = ('.flac', '.mp3', '.m4a', '.wav', '.ogg', '.ape')

for d in (DOWNLOAD_DIR, DATA_DIR):
    d.mkdir(parents=True, exist_ok=True)

def log(m):
    print(f"{time.strftime('%F %T')} {m}", flush=True)

# ---------------------------------------------------------------- state
state = {
    'soulseek': 'starting',          # starting | online | offline | disabled
    'cleanup_old': os.environ.get('CLEANUP_OLD', 'false').lower() == 'true',
    'quality': 'flac-first',
}
candidates = {}   # id -> candidate dict (from last searches)
jobs = {}         # id -> job dict
jobs_lock = threading.Lock()
JOBS_FILE = DATA_DIR / 'jobs.json'

def save_jobs():
    try:
        JOBS_FILE.write_text(json.dumps(list(jobs.values()), ensure_ascii=False))
    except Exception as e:
        log(f"save_jobs err {e}")

def load_jobs():
    if JOBS_FILE.exists():
        try:
            for j in json.loads(JOBS_FILE.read_text()):
                if j.get('status') in ('downloading', 'queued', 'archiving'):
                    j['status'] = 'interrupted'
                jobs[j['id']] = j
        except Exception:
            pass

# ---------------------------------------------------------------- soulseek
class Soulseek:
    def __init__(self):
        self.loop = None
        self.client = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        if not SLSK_USER or not SLSK_PASS:
            state['soulseek'] = 'disabled'
            log('Soulseek disabled: no credentials')
            return
        self.thread.start()

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._main())

    async def _main(self):
        from aioslsk.client import SoulSeekClient
        from aioslsk.settings import Settings, CredentialsSettings, SharedDirectorySettingEntry
        while True:
            try:
                settings = Settings(credentials=CredentialsSettings(
                    username=SLSK_USER, password=SLSK_PASS))
                settings.network.listening.port = SLSK_PORT
                settings.network.listening.obfuscated_port = SLSK_PORT + 1
                settings.network.upnp.enabled = False
                settings.shares.download = str(DOWNLOAD_DIR)
                if MUSIC_DIR.exists():
                    settings.shares.directories = [
                        SharedDirectorySettingEntry(path=str(MUSIC_DIR))]
                self.client = SoulSeekClient(settings)
                await self.client.start()
                await self.client.login()
                state['soulseek'] = 'online'
                log(f"Soulseek online as {SLSK_USER} (listen {SLSK_PORT})")
                # keep alive; aioslsk reconnects internally on most drops
                while True:
                    await asyncio.sleep(60)
            except Exception as e:
                state['soulseek'] = 'offline'
                log(f"Soulseek error: {e!r}; retry in 60s")
                try:
                    if self.client:
                        await self.client.stop()
                except Exception:
                    pass
                await asyncio.sleep(60)

    def call(self, coro, timeout=120):
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout)

slsk = Soulseek()

def soulseek_search(query):
    """Search and group results into album-folder candidates, FLAC first."""
    async def _search():
        req = await slsk.client.searches.search(query)
        await asyncio.sleep(SEARCH_WAIT)
        return req
    req = slsk.call(_search(), timeout=SEARCH_WAIT + 30)
    folders = defaultdict(list)
    meta = {}
    for r in req.results:
        if r.username == SLSK_USER:
            continue
        for item in r.shared_items:
            fn = item.filename
            if not fn.lower().endswith(AUDIO):
                continue
            folder = fn.rsplit('\\', 1)[0] if '\\' in fn else fn.rsplit('/', 1)[0]
            key = (r.username, folder)
            folders[key].append({'filename': fn, 'size': item.filesize})
            meta[key] = {'free_slots': r.has_free_slots, 'avg_speed': r.avg_speed,
                         'queue': r.queue_size}
    out = []
    for (user, folder), items in folders.items():
        flac = [i for i in items if i['filename'].lower().endswith('.flac')]
        use = flac if len(flac) >= max(2, len(items) - 1) else items
        if len(use) < 2:
            continue
        total = sum(i['size'] for i in use)
        name = folder.replace('\\', '/').rstrip('/').split('/')[-1]
        m = meta[(user, folder)]
        is_flac = len(flac) == len(use)
        score = (0 if is_flac else 1, 0 if m['free_slots'] else 1,
                 m['queue'], -abs(m['avg_speed']), -len(use))
        cid = uuid.uuid4().hex[:12]
        cand = {'id': cid, 'user': user, 'folder': folder, 'name': name,
                'tracks': len(use), 'size_mb': round(total / 1048576, 1),
                'flac': is_flac, 'free_slots': m['free_slots'],
                'queue': m['queue'], 'avg_speed_kbps': round(m['avg_speed'] / 1024),
                'items': sorted(use, key=lambda i: i['filename']), '_score': score}
        candidates[cid] = cand
        out.append(cand)
    out.sort(key=lambda c: c['_score'])
    # collapse near-duplicates: same track count + similar size keep best few
    return [{k: v for k, v in c.items() if k not in ('items', '_score', 'folder')}
            for c in out[:30]]

# ---------------------------------------------------------------- download jobs
def safe_name(name):
    return ''.join(c if c not in '/\\:*?"<>|' else '_' for c in str(name)).strip() or 'Unknown'

def norm_title(s):
    s = fix_meta.clean_title(pathlib.Path(str(s)).stem)
    return re.sub(r'[^0-9a-z\u4e00-\u9fff\uac00-\ud7a3]+', '', s.lower())

def cleanup_old_singles(new_album_dir, log_fn=log):
    """After lossless album is in: remove old low-quality copies of same titles
    elsewhere in the library, preserving their .lrc next to the new file."""
    removed = []
    new_titles = {}
    for f in pathlib.Path(new_album_dir).iterdir():
        if f.suffix.lower() == '.flac':
            new_titles[norm_title(f.name)] = f
    if not new_titles:
        return removed
    for f in MUSIC_DIR.rglob('*'):
        if not f.is_file() or f.suffix.lower() not in ('.mp3', '.m4a'):
            continue
        if pathlib.Path(new_album_dir) in f.parents:
            continue
        key = norm_title(f.name)
        if key in new_titles:
            lrc = f.with_suffix('.lrc')
            target_lrc = new_titles[key].with_suffix('.lrc')
            if lrc.exists() and not target_lrc.exists():
                shutil.copy2(lrc, target_lrc)
            f.unlink()
            if lrc.exists():
                lrc.unlink()
            removed.append(str(f.relative_to(MUSIC_DIR)))
            log_fn(f"CLEANUP old single {f}")
            try:
                if not any(f.parent.iterdir()):
                    f.parent.rmdir()
            except OSError:
                pass
    return removed

def run_job(job, cand, artist, album, fallbacks=None):
    job['status'] = 'downloading'
    save_jobs()
    total = sum(i['size'] for i in cand['items'])
    job['total_mb'] = round(total / 1048576, 1)

    async def _download():
        transfers = []
        for item in cand['items']:
            t = await slsk.client.transfers.download(cand['user'], item['filename'])
            transfers.append(t)
        last_done, last_change = 0, time.time()
        while True:
            await asyncio.sleep(5)
            done = sum(t.bytes_transfered for t in transfers)
            if done != last_done:
                last_done, last_change = done, time.time()
            elif time.time() - last_change > 150:
                for t in transfers:
                    try:
                        await slsk.client.transfers.abort(t)
                    except Exception:
                        pass
                return transfers, ['stalled: no bytes for 150s']
            job['done_mb'] = round(done / 1048576, 1)
            job['progress'] = round(done * 100 / total) if total else 0
            job['files_done'] = sum(1 for t in transfers
                                    if 'COMPLETE' in str(t.state.VALUE))
            save_jobs()
            states = [str(t.state.VALUE) for t in transfers]
            if all('COMPLETE' in s for s in states):
                return transfers, []
            if all(any(k in s for k in ('COMPLETE', 'FAILED', 'ABORTED'))
                   for s in states):
                failed = [t.remote_path for t in transfers
                          if 'COMPLETE' not in str(t.state.VALUE)]
                return transfers, failed
    try:
        transfers, failed = slsk.call(_download(), timeout=6 * 3600)
    except Exception as e:
        transfers, failed = [], [repr(e)]
    if failed and fallbacks:
        nxt = fallbacks[0]
        job['user'] = nxt['user']; job['name'] = nxt['name']
        job['progress'] = 0; job['done_mb'] = 0
        log(f"JOB fallback to {nxt['user']} ({len(failed)} failed)")
        save_jobs()
        return run_job(job, nxt, artist, album, fallbacks[1:])
    if failed:
        job['status'] = 'failed'
        job['error'] = f"{len(failed)} 首下载失败（对方拒绝、离线或无速度），换个源重试"
        save_jobs(); return
    # archive
    job['status'] = 'archiving'; save_jobs()
    try:
        local_files = [pathlib.Path(t.local_path) for t in transfers if t.local_path]
        # artist/album from tags of first file, fallback to user input
        tag_artist, tag_album = artist, album
        if local_files:
            try:
                _, ta, tb, *_ = fix_meta.track_tags(local_files[0])
                tag_artist = artist or ta
                tag_album = album or tb
            except Exception:
                pass
        dest = MUSIC_DIR / safe_name(tag_artist or 'Unknown Artist') / \
            safe_name(tag_album or cand['name'])
        dest.mkdir(parents=True, exist_ok=True)
        for f in local_files:
            if f.exists():
                target = dest / f.name
                if target.exists():
                    f.unlink()
                else:
                    shutil.move(str(f), target)
        stats = fix_meta.fix_album(dest, log)
        removed = cleanup_old_singles(dest) if state['cleanup_old'] else []
        job.update({'status': 'done', 'progress': 100,
                    'album_dir': str(dest.relative_to(MUSIC_DIR)),
                    'fix': stats, 'cleaned': removed})
        log(f"JOB DONE {dest} fix={stats} cleaned={len(removed)}")
    except Exception as e:
        job['status'] = 'failed'; job['error'] = repr(e)
    save_jobs()

# ---------------------------------------------------------------- library
def scan_library():
    albums = []
    if not MUSIC_DIR.exists():
        return albums
    for artist_dir in sorted(MUSIC_DIR.iterdir()):
        if not artist_dir.is_dir():
            continue
        for album_dir in sorted(artist_dir.iterdir()):
            if not album_dir.is_dir():
                continue
            tracks = [f for f in sorted(album_dir.iterdir())
                      if f.is_file() and f.suffix.lower() in AUDIO]
            if not tracks:
                continue
            rel = str(album_dir.relative_to(MUSIC_DIR))
            cover = f"api/cover?album={urllib.parse.quote(rel)}"
            flac = sum(1 for t in tracks if t.suffix.lower() == '.flac')
            albums.append({
                'artist': artist_dir.name, 'album': album_dir.name, 'dir': rel,
                'tracks': len(tracks), 'flac': flac, 'cover': cover,
                'mtime': max(t.stat().st_mtime for t in tracks),
                'size_mb': round(sum(t.stat().st_size for t in tracks) / 1048576, 1),
            })
    albums.sort(key=lambda a: -a['mtime'])
    return albums

def album_tracks(rel):
    album_dir = (MUSIC_DIR / rel).resolve()
    if MUSIC_DIR.resolve() not in album_dir.parents and album_dir != MUSIC_DIR.resolve():
        return []
    out = []
    for f in sorted(album_dir.iterdir()):
        if f.is_file() and f.suffix.lower() in AUDIO:
            try:
                title, artist, album, *_ = fix_meta.track_tags(f)
            except Exception:
                title, artist = fix_meta.clean_title(f.stem), album_dir.parent.name
            out.append({'title': title, 'artist': artist,
                        'file': str(f.relative_to(MUSIC_DIR)),
                        'format': f.suffix.lower().lstrip('.').upper(),
                        'lrc': f.with_suffix('.lrc').exists()})
    return out

def navidrome_stream_url(file_rel):
    """Subsonic stream URL if Navidrome credentials configured, else None."""
    if not (NAVIDROME_USER and NAVIDROME_PASS):
        return None
    # find song id by searching title
    title = fix_meta.clean_title(pathlib.Path(file_rel).stem)
    salt = uuid.uuid4().hex[:8]
    token = hashlib.md5((NAVIDROME_PASS + salt).encode()).hexdigest()
    auth = urllib.parse.urlencode({'u': NAVIDROME_USER, 't': token, 's': salt,
                                   'v': '1.16.1', 'c': 'music-app', 'f': 'json'})
    try:
        url = f"{NAVIDROME_URL}/rest/search3?{auth}&query={urllib.parse.quote(title)}&songCount=5"
        data = json.loads(urllib.request.urlopen(url, timeout=10).read())
        songs = data['subsonic-response']['searchResult3'].get('song', [])
        if songs:
            return f"{NAVIDROME_URL}/rest/stream?{auth}&id={songs[0]['id']}"
    except Exception as e:
        log(f"navidrome stream lookup err {e}")
    return None

# ---------------------------------------------------------------- http
STATIC = pathlib.Path(__file__).parent / 'static'
sessions = {}   # token -> expiry epoch
SESSION_TTL = 30 * 86400
PUBLIC = {'/login': 'login.html', '/manifest.json': 'manifest.json',
          '/apple-touch-icon.png': 'apple-touch-icon.png',
          '/icon-192.png': 'icon-192.png', '/icon-512.png': 'icon-512.png',
          '/login-bg.jpg': 'login-bg.jpg'}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _session_token(self):
        for part in self.headers.get('Cookie', '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'music_session':
                return v
        return ''

    def _auth_ok(self):
        if not WEB_PASS:
            return True
        exp = sessions.get(self._session_token())
        return bool(exp and exp > time.time())

    def _redirect(self, loc, cookie=None):
        self.send_response(302)
        self.send_header('Location', loc)
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()

    def _serve_static(self, name):
        f = STATIC / name
        if not f.exists():
            self._json({'error': 'not found'}, 404); return
        data = f.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type',
                         mimetypes.guess_type(name)[0] or 'application/octet-stream')
        if name.endswith('.html'):
            self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'max-age=86400' if name.endswith('.png')
                         else 'no-cache')
        self.end_headers(); self.wfile.write(data)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get('Content-Length', 0))
        return json.loads(self.rfile.read(n) or b'{}') if n else {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)
        if path in PUBLIC:
            if path == '/login' and self._auth_ok():
                self._redirect('./'); return
            self._serve_static(PUBLIC[path]); return
        if not self._auth_ok():
            if path.startswith('/api/'):
                self._json({'error': '未登录'}, 401)
            else:
                self._redirect('login')
            return
        try:
            if path in ('/', '/index.html'):
                self._serve_static('index.html')
            elif path == '/api/status':
                total = sum(a['size_mb'] for a in scan_library())
                self._json({'soulseek': state['soulseek'], 'user': SLSK_USER,
                            'cleanup_old': state['cleanup_old'],
                            'library_gb': round(total / 1024, 2),
                            'navidrome': bool(NAVIDROME_USER)})
            elif path == '/api/library':
                self._json({'albums': scan_library()})
            elif path == '/api/album':
                self._json({'tracks': album_tracks(qs.get('dir', [''])[0])})
            elif path == '/api/jobs':
                with jobs_lock:
                    self._json({'jobs': sorted(jobs.values(),
                                               key=lambda j: -j.get('created', 0))})
            elif path == '/api/cover':
                rel = qs.get('album', [''])[0]
                album_dir = (MUSIC_DIR / rel).resolve()
                for n in ('cover.jpg', 'cover.png', 'folder.jpg', 'front.jpg'):
                    f = album_dir / n
                    if f.exists():
                        data = f.read_bytes()
                        self.send_response(200)
                        self.send_header('Content-Type',
                                         mimetypes.guess_type(str(f))[0] or 'image/jpeg')
                        self.send_header('Content-Length', str(len(data)))
                        self.send_header('Cache-Control', 'max-age=86400')
                        self.end_headers(); self.wfile.write(data); return
                # fall back to embedded picture of first track
                for f in sorted(album_dir.iterdir()):
                    if f.is_file() and f.suffix.lower() in AUDIO:
                        try:
                            _, _, _, has_cover, _, audio = fix_meta.track_tags(f)
                            data = None
                            if f.suffix.lower() == '.flac' and audio.pictures:
                                data = audio.pictures[0].data
                            elif f.suffix.lower() == '.mp3' and audio.tags:
                                for k in audio.tags.keys():
                                    if k.startswith('APIC'):
                                        data = audio.tags[k].data; break
                            elif f.suffix.lower() == '.m4a' and audio.tags and 'covr' in audio.tags:
                                data = bytes(audio.tags['covr'][0])
                            if data:
                                self.send_response(200)
                                self.send_header('Content-Type', 'image/jpeg')
                                self.send_header('Content-Length', str(len(data)))
                                self.send_header('Cache-Control', 'max-age=86400')
                                self.end_headers(); self.wfile.write(data); return
                        except Exception:
                            pass
                        break
                self._json({'error': 'no cover'}, 404)
            elif path == '/api/lyrics':
                f = (MUSIC_DIR / qs.get('file', [''])[0]).resolve()
                lrc = f.with_suffix('.lrc')
                self._json({'lyrics': lrc.read_text(encoding='utf-8', errors='ignore')
                            if lrc.exists() else ''})
            elif path == '/api/stream':
                self._stream(qs.get('file', [''])[0])
            else:
                self._json({'error': 'not found'}, 404)
        except Exception as e:
            log(f"GET {path} err {e!r}")
            self._json({'error': str(e)}, 500)

    def _stream(self, rel):
        # Prefer Navidrome Subsonic streaming; fall back to local file w/ Range.
        nd = navidrome_stream_url(rel)
        if nd:
            try:
                req = urllib.request.Request(nd)
                if self.headers.get('Range'):
                    req.add_header('Range', self.headers['Range'])
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.send_response(r.status)
                    for k in ('Content-Type', 'Content-Length', 'Content-Range'):
                        if r.headers.get(k):
                            self.send_header(k, r.headers[k])
                    self.send_header('Accept-Ranges', 'bytes')
                    self.end_headers()
                    shutil.copyfileobj(r, self.wfile)
                return
            except Exception as e:
                log(f"navidrome stream err {e}, fallback local")
        f = (MUSIC_DIR / rel).resolve()
        if MUSIC_DIR.resolve() not in f.parents or not f.exists():
            self._json({'error': 'not found'}, 404); return
        size = f.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get('Range', '')
        m = re.match(r'bytes=(\d+)-(\d*)', rng)
        if m:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        self.send_response(206 if m else 200)
        self.send_header('Content-Type',
                         mimetypes.guess_type(str(f))[0] or 'application/octet-stream')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(end - start + 1))
        self.end_headers()
        with open(f, 'rb') as fh:
            fh.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = fh.read(min(262144, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == '/login':
            n = int(self.headers.get('Content-Length', 0))
            form = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'ignore'))
            user = form.get('username', [''])[0]
            pw = form.get('password', [''])[0]
            if hmac.compare_digest(user, WEB_USER) and \
                    hmac.compare_digest(pw, WEB_PASS):
                token = secrets.token_urlsafe(32)
                sessions[token] = time.time() + SESSION_TTL
                self._redirect('./', f'music_session={token}; HttpOnly; '
                                     f'SameSite=Lax; Max-Age={SESSION_TTL}')
            else:
                time.sleep(0.6)
                self._redirect('login?error=1')
            return
        if parsed.path == '/logout':
            sessions.pop(self._session_token(), None)
            self._redirect('login', 'music_session=; HttpOnly; SameSite=Lax; '
                                    'Max-Age=0')
            return
        if not self._auth_ok():
            self._json({'error': '未登录'}, 401); return
        try:
            body = self._body()
            if parsed.path == '/api/search':
                if state['soulseek'] != 'online':
                    self._json({'error': f"Soulseek 未连接（{state['soulseek']}）"}, 503)
                    return
                query = (body.get('query') or '').strip()
                if not query:
                    self._json({'error': '请输入歌手和专辑名'}, 400); return
                results = soulseek_search(query + ' FLAC')
                if not results:
                    results = soulseek_search(query)
                self._json({'results': results})
            elif parsed.path == '/api/download':
                cand = candidates.get(body.get('candidate_id', ''))
                if not cand:
                    self._json({'error': '结果已过期，请重新搜索'}, 400); return
                job = {'id': uuid.uuid4().hex[:12], 'name': cand['name'],
                       'artist': body.get('artist', ''), 'album': body.get('album', ''),
                       'user': cand['user'], 'tracks': cand['tracks'],
                       'status': 'queued', 'progress': 0, 'created': time.time()}
                with jobs_lock:
                    jobs[job['id']] = job
                save_jobs()
                fallbacks = [candidates[i] for i in body.get('fallback_ids', [])
                             if i in candidates and candidates[i] is not cand][:4]
                threading.Thread(target=run_job,
                                 args=(job, cand, body.get('artist', ''),
                                       body.get('album', ''), fallbacks),
                                 daemon=True).start()
                self._json({'job': job})
            elif parsed.path == '/api/settings':
                if 'cleanup_old' in body:
                    state['cleanup_old'] = bool(body['cleanup_old'])
                self._json({'cleanup_old': state['cleanup_old']})
            elif parsed.path == '/api/fix':
                stats = fix_meta.fix_library(MUSIC_DIR, log)
                self._json({'fix': stats})
            else:
                self._json({'error': 'not found'}, 404)
        except Exception as e:
            log(f"POST {parsed.path} err {e!r}")
            self._json({'error': str(e)}, 500)

def main():
    load_jobs()
    slsk.start()
    server = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    log(f"music-app on :{PORT} music={MUSIC_DIR} downloads={DOWNLOAD_DIR}")
    server.serve_forever()

if __name__ == '__main__':
    main()
