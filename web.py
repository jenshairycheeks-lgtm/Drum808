"""
Drum web interface: pattern editor, mixer, sound output, routing and kit manager over Wi-Fi.
Started from drum.py; talks to the same sequencer / hub / sounds objects.
"""
import os, re, json, time, random, secrets, shutil, socket, threading, urllib.parse
import exporters
import http.client, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AUDIO_EXT = (".wav", ".ogg", ".flac", ".mp3")
KIT_RE = re.compile(r"^[A-Za-z0-9 _\-]{1,32}$")
FILE_RE = re.compile(r"^\d{1,3}_[A-Za-z0-9 _\-\.]{1,60}$")
MAX_UPLOAD = 30 * 1024 * 1024
SONG_RE = re.compile(r"^[A-Z0-9 _\-]{1,24}$")


def clean_song_name(name):
    out = "".join(c for c in str(name).upper() if (c.isalnum() and c.isascii()) or c in " -_")
    return " ".join(out.split())[:24]


def file_safe(name):
    return name.replace(" ", "-") or "SONG"


def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))      # no packet is sent
        ip = s.getsockname()[0]
        s.close()
        return None if ip.startswith("127.") else ip
    except Exception:
        return None


class WebApp:
    def __init__(self, app_dir, config, seq, hub, sounds, state, editor, rows, log):
        self.dir, self.cfg, self.seq, self.hub = app_dir, config, seq, hub
        self.sounds, self.state, self.editor, self.rows, self.log = sounds, state, editor, rows, log
        self.port = int(config.get("web_port", "8080"))
        self.tokens = set()
        pin_path = os.path.join(app_dir, "web_pin.txt")
        try:
            self.pin = open(pin_path).read().strip()
        except FileNotFoundError:
            self.pin = ""
        if not re.fullmatch(r"\d{4,10}", self.pin or ""):
            self.pin = "%06d" % random.SystemRandom().randint(0, 999999)
            with open(pin_path, "w") as f:
                f.write(self.pin); f.flush(); os.fsync(f.fileno())
        self.ip = None
        self.rev = 0

    # ------------------------------------------------------------ helpers
    def kits_dir(self): return os.path.join(self.dir, "kits")

    def list_kits(self):
        out = {}
        for k in sorted(os.listdir(self.kits_dir())):
            p = os.path.join(self.kits_dir(), k)
            if os.path.isdir(p) and KIT_RE.match(k):
                out[k] = sorted(f for f in os.listdir(p) if f.lower().endswith(AUDIO_EXT))
        return out

    def bump(self): self.rev += 1

    def songs_dir(self):
        d = os.path.join(self.dir, "songs")
        os.makedirs(d, exist_ok=True)
        return d

    def list_songs(self):
        return sorted(f[:-5] for f in os.listdir(self.songs_dir()) if f.endswith(".json") and SONG_RE.match(f[:-5]))

    def write_json(self, path, data):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)

    def send_to_t5(self, address, load):
        """Upload the current song to the T5's web page (needs the T5 firmware with Songs)."""
        address = (address or "").strip().replace("http://", "").strip("/")
        if not re.fullmatch(r"[A-Za-z0-9.\-]{1,64}(:\d{1,5})?", address):
            return {"error": "Enter the T5's address, e.g. t5seq.local or 192.168.1.42"}
        host, _, port = address.partition(":")
        data, notes = exporters.to_t5s(self.seq.to_dict(), self.rows)
        fname = file_safe(self.seq.name) + ".t5s"
        boundary = uuid.uuid4().hex
        body = (("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                 "Content-Type: application/octet-stream\r\n\r\n" % (boundary, fname)).encode()
                + data + ("\r\n--%s--\r\n" % boundary).encode())
        try:
            conn = http.client.HTTPConnection(host, int(port or 80), timeout=15)
            conn.request("POST", "/api/song/upload" + ("?load=1" if load else ""), body,
                         {"Content-Type": "multipart/form-data; boundary=" + boundary})
            resp = conn.getresponse()
            raw = resp.read()
            conn.close()
        except socket.gaierror:
            return {"error": "Couldn't find %s on the network. Try the T5's IP address instead "
                             "(it's on the T5's Wi-Fi screen)." % host}
        except (OSError, http.client.HTTPException) as e:
            return {"error": "Couldn't reach the T5 at %s (%s). Is its Wi-Fi on?" % (address, e)}
        if resp.status == 404:
            return {"error": "The T5 answered, but its firmware doesn't take songs yet. Flash the updated T5 firmware."}
        try:
            res = json.loads(raw)
        except ValueError:
            return {"error": "Unexpected answer from the T5 (HTTP %d)." % resp.status}
        if not res.get("ok"):
            return {"error": "The T5 said: %s" % res.get("error", "upload failed")}
        if self.cfg.get("t5_address") != address:
            self.set_config_value("t5_address", address)
        self.log("sent to T5:", address, res)
        msg = "Sent to the T5 as %s" % res.get("name")
        msg += " and loaded." if res.get("loading") else (" (load it on the T5)." if not load else
                                                           " - the T5 was busy, so load it there.")
        return {"ok": True, "message": msg, "notes": notes}

    def export_info(self):
        _, notes = exporters.to_t5s(self.seq.to_dict(), self.rows)
        order = exporters.song_patterns(self.seq.to_dict())[:exporters.T5_CLIPS]
        return {"clips": [p + 1 for p in order], "notes": notes}

    def audio_state(self):
        a = getattr(self, "audio", None)
        if a is None:
            return {"outputs": [], "wanted": "", "current": ""}
        return {"outputs": list(a.outputs), "wanted": a.wanted, "current": a.current or ""}

    def light_state(self):
        s = self.seq
        a_rev = getattr(getattr(self, "audio", None), "rev", 0)
        return {"rev": self.rev + getattr(s, "rev", 0) + getattr(self.hub, "rev", 0) + a_rev, "step": s.step if s.running() else -1,
                "running": s.running(), "external": s.external(),
                "bpm": round(s.display_bpm() or 0, 1), "current": s.current, "queued": s.queued,
                "devices": [n for n, _ in self.hub.names()],
                "song_mode": s.song_mode, "song_pos": s.song_pos if s.song else -1,
                "activity": {n: (time.time() - t < 0.4) for n, t in list(self.hub.activity.items())}}

    def full_state(self):
        d = self.light_state()
        names = [n for n, _ in self.hub.names()]
        d.update({"patterns": self.seq.patterns, "int_bpm": self.seq.bpm,
                  "rows": [[label, note] for label, note in self.rows],
                  "routes": {n: self.hub.route_for(n) for n in names},
                  "remaps": dict(self.hub.remaps), "drum_ch": self.hub.drum_channel() + 1,
                  "kits": self.list_kits(), "kit": self.cfg["kit"],
                  "has_clipboard": self.editor.clipboard is not None,
                  "name": self.seq.name, "song": self.seq.song, "saved_songs": self.list_songs(),
                  "export": self.export_info(),
                  "mix": {"master": self.seq.master_vol, "rows": self.seq.row_vols},
                  "audio": self.audio_state(), "t5_address": self.cfg.get("t5_address", "t5seq.local")})
        return d

    def set_config_value(self, key, value):
        path = os.path.join(self.dir, "config.ini")
        try:
            lines = open(path).read().splitlines()
        except FileNotFoundError:
            lines = []
        done = False
        for i, line in enumerate(lines):
            if re.match(r"\s*%s\s*=" % re.escape(key), line):
                lines[i] = "%s = %s" % (key, value); done = True
        if not done:
            lines.append("%s = %s" % (key, value))
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n"); f.flush(); os.fsync(f.fileno())
        self.cfg[key] = value

    # ------------------------------------------------------------ actions
    def api(self, path, body):
        s, st = self.seq, self.state
        if path == "/api/cell":
            p, r, c, v = int(body["p"]), int(body["r"]), int(body["s"]), int(body["v"])
            s.patterns[p][r][c] = max(0, min(2, v)); s.touched()
        elif path == "/api/pattern":
            act, p = body["action"], int(body.get("p", s.current))
            if act == "select":
                if s.running(): s.queued = p % len(s.patterns)
                else: s.current, s.queued = p % len(s.patterns), None
            elif act == "copy":
                self.editor.clipboard = [list(r) for r in s.patterns[p]]
            elif act == "paste" and self.editor.clipboard:
                s.patterns[p] = [list(r) for r in self.editor.clipboard]
            elif act == "clear":
                for row in s.patterns[p]: row[:] = [0] * len(row)
            s.touched()
        elif path == "/api/tempo":
            s.bpm = max(40.0, min(300.0, float(body["bpm"]))); s.touched()
        elif path == "/api/transport":
            if not s.toggle_internal():
                return {"error": "The T5 is sending clock, so it controls play/stop."}
        elif path == "/api/route":
            self.hub.set_route(body["src"], body["dst"], bool(body["on"]))
        elif path == "/api/remap":
            ch = int(body.get("ch") or 0)
            self.hub.set_remap(body["src"], ch if 1 <= ch <= 16 else None)
        elif path == "/api/kit/select":
            kit = body["kit"]
            if not KIT_RE.match(kit) or not os.path.isdir(os.path.join(self.kits_dir(), kit)):
                return {"error": "No such kit"}
            self.set_config_value("kit", kit)
            st.reload_kit = kit
        elif path == "/api/kit/new":
            kit = body["kit"].strip()
            if not KIT_RE.match(kit):
                return {"error": "Kit names can use letters, numbers, spaces, - and _ (max 32)."}
            dst = os.path.join(self.kits_dir(), kit)
            if os.path.exists(dst):
                return {"error": "That kit already exists"}
            src = body.get("copy_from")
            if src and KIT_RE.match(src) and os.path.isdir(os.path.join(self.kits_dir(), src)):
                shutil.copytree(os.path.join(self.kits_dir(), src), dst)
            else:
                os.makedirs(dst)
            os.sync()
        elif path == "/api/kit/delete_file":
            kit, fn = body["kit"], body["file"]
            if not (KIT_RE.match(kit) and FILE_RE.match(fn)):
                return {"error": "Bad name"}
            try: os.remove(os.path.join(self.kits_dir(), kit, fn))
            except FileNotFoundError: pass
            os.sync()
            if kit == self.cfg["kit"]: st.reload_kit = kit
        elif path == "/api/song/chain":
            chain = []
            for item in body.get("song", [])[:64]:
                chain.append([int(item[0]) % len(s.patterns), max(1, min(64, int(item[1])))])
            s.song = chain
            if not chain: s.song_mode = False
            s.song_fresh = True
            s.touched()
        elif path == "/api/song/mode":
            if body.get("on") and not s.song:
                return {"error": "Add some patterns to the song chain first."}
            s.song_mode, s.song_fresh = bool(body.get("on")), True
            s.touched()
        elif path == "/api/song/save":
            name = clean_song_name(body.get("name", ""))
            if not name:
                return {"error": "Give the song a name (letters, numbers, spaces, - and _)."}
            s.name = name
            self.write_json(os.path.join(self.songs_dir(), name + ".json"), s.to_dict())
            s.touched()
        elif path == "/api/song/load":
            name = body.get("name", "")
            if not SONG_RE.match(name):
                return {"error": "Bad name"}
            s.from_dict(json.load(open(os.path.join(self.songs_dir(), name + ".json"))))
            s.name = name
        elif path == "/api/song/delete":
            name = body.get("name", "")
            if SONG_RE.match(name):
                try: os.remove(os.path.join(self.songs_dir(), name + ".json"))
                except FileNotFoundError: pass
        elif path == "/api/song/new":
            s.from_dict({"name": "UNTITLED", "bpm": s.bpm})
        elif path == "/api/song/send_t5":
            res = self.send_to_t5(body.get("address", ""), bool(body.get("load", True)))
            if "ok" in res:
                self.bump()
            return res
        elif path == "/api/mix":
            row, vol = int(body["row"]), max(0, min(127, int(body["vol"])))
            if row < 0: s.master_vol = vol
            elif row < len(s.row_vols): s.row_vols[row] = vol
            s.touched()
        elif path == "/api/audio":
            a = getattr(self, "audio", None)
            if a is None:
                return {"error": "Sound output can't be changed"}
            a.request = str(body.get("output", ""))[:200]      # applied by the app's main loop
        elif path == "/api/audition":
            note = int(body["note"])
            if self.sounds.play(note, 110):
                st.flash[note] = (time.time(), 110)
        else:
            return None
        self.bump()
        return {"ok": True}

    def upload(self, kit, note, name, data):
        if not KIT_RE.match(kit) or not os.path.isdir(os.path.join(self.kits_dir(), kit)):
            return {"error": "No such kit"}
        base, ext = os.path.splitext(os.path.basename(name))
        ext = ext.lower()
        if ext not in AUDIO_EXT:
            return {"error": "Use WAV, OGG, FLAC or MP3 files"}
        base = re.sub(r"^\d+_", "", base)
        base = re.sub(r"[^A-Za-z0-9 _\-]", "_", base)[:40] or "sample"
        fn = "%d_%s%s" % (int(note), base, ext)
        folder = os.path.join(self.kits_dir(), kit)
        for old in os.listdir(folder):                 # one sound per drum: replace the old one
            if old.split("_")[0] == str(int(note)) and old.lower().endswith(AUDIO_EXT):
                os.remove(os.path.join(folder, old))
        tmp = os.path.join(folder, ".upload.tmp")
        with open(tmp, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, os.path.join(folder, fn))
        os.sync()
        if kit == self.cfg["kit"]:
            self.state.reload_kit = kit
        self.bump()
        self.log("uploaded", kit, fn, len(data), "bytes")
        return {"ok": True, "file": fn}

    # ------------------------------------------------------------ server
    def start(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a): pass

            def send(self, code, body, ctype="application/json", extra=None):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                elif isinstance(body, str):
                    body = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def authed(self):
                for part in self.headers.get("Cookie", "").split(";"):
                    k, _, v = part.strip().partition("=")
                    if k == "d808" and v in app.tokens:
                        return True
                return False

            def body_bytes(self):
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n > MAX_UPLOAD:
                    raise ValueError("File too large (max 30 MB)")
                return self.rfile.read(n) if n else b""

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                if not self.authed():
                    if path.startswith("/api/") or path.startswith("/kitfile/"):
                        return self.send(401, {"error": "login"})
                    return self.send(200, LOGIN_HTML, "text/html; charset=utf-8")
                if path == "/":
                    return self.send(200, PAGE_HTML, "text/html; charset=utf-8")
                if path == "/api/state":
                    return self.send(200, app.light_state())
                if path == "/api/full":
                    return self.send(200, app.full_state())
                if path.startswith("/download/"):
                    kind = path.split("/")[2] if path.count("/") >= 2 else ""
                    fn = file_safe(app.seq.name)
                    if kind == "t5s":
                        data, _ = exporters.to_t5s(app.seq.to_dict(), app.rows)
                        return self.send(200, data, "application/octet-stream",
                                         {"Content-Disposition": 'attachment; filename="%s.t5s"' % fn})
                    if kind == "midi":
                        return self.send(200, exporters.to_midi(app.seq.to_dict(), app.rows), "audio/midi",
                                         {"Content-Disposition": 'attachment; filename="%s.mid"' % fn})
                    if kind == "json":
                        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                        name = q.get("name", [""])[0]
                        if name and SONG_RE.match(name):
                            p = os.path.join(app.songs_dir(), name + ".json")
                            if not os.path.isfile(p):
                                return self.send(404, {"error": "not found"})
                            data, fn = open(p, "rb").read(), file_safe(name)
                        else:
                            data = json.dumps(app.seq.to_dict()).encode()
                        return self.send(200, data, "application/json",
                                         {"Content-Disposition": 'attachment; filename="%s.drum.json"' % fn})
                m = re.match(r"^/kitfile/([^/]+)/([^/]+)$", path)
                if m:
                    kit, fn = urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
                    p = os.path.join(app.kits_dir(), kit, fn)
                    if KIT_RE.match(kit) and FILE_RE.match(fn) and os.path.isfile(p):
                        ext = os.path.splitext(fn)[1].lower()
                        ctype = {".wav": "audio/wav", ".ogg": "audio/ogg", ".flac": "audio/flac",
                                 ".mp3": "audio/mpeg"}.get(ext, "application/octet-stream")
                        return self.send(200, open(p, "rb").read(), ctype)
                self.send(404, {"error": "not found"})

            def do_POST(self):
                path = urllib.parse.urlparse(self.path).path
                try:
                    raw = self.body_bytes()
                except ValueError as e:
                    return self.send(413, {"error": str(e)})
                if path == "/login":
                    form = urllib.parse.parse_qs(raw.decode(errors="replace"))
                    if secrets.compare_digest(form.get("pin", [""])[0].strip(), app.pin):
                        tok = secrets.token_hex(16)
                        app.tokens.add(tok)
                        return self.send(303, "", "text/plain", {
                            "Location": "/",
                            "Set-Cookie": "d808=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % tok})
                    time.sleep(1.0)
                    return self.send(200, LOGIN_HTML.replace("<!--ERR-->", "<p class=err>Wrong PIN</p>"),
                                     "text/html; charset=utf-8")
                if not self.authed():
                    return self.send(401, {"error": "login"})
                if path == "/api/song/upload":
                    try:
                        data = json.loads(raw)
                        if not isinstance(data.get("patterns"), list):
                            raise ValueError("not a Drum song file")
                        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                        name = clean_song_name(data.get("name") or q.get("name", ["SONG"])[0].rsplit(".", 1)[0]) or "SONG"
                        base, n = name, 2
                        while os.path.exists(os.path.join(app.songs_dir(), name + ".json")):
                            name = ("%s-%d" % (base[:21], n)); n += 1
                        data["name"] = name
                        app.write_json(os.path.join(app.songs_dir(), name + ".json"), data)
                        app.bump()
                        return self.send(200, {"ok": True, "name": name})
                    except Exception as e:
                        return self.send(400, {"error": "Couldn't read that file: %s" % e})
                if path == "/api/upload":
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    try:
                        res = app.upload(q["kit"][0], int(q["note"][0]), q["name"][0], raw)
                    except Exception as e:
                        res = {"error": repr(e)}
                    return self.send(200 if "ok" in res else 400, res)
                try:
                    body = json.loads(raw or b"{}")
                    res = app.api(path, body)
                except Exception as e:
                    app.log("web api error", path, repr(e))
                    return self.send(400, {"error": str(e)})
                if res is None:
                    return self.send(404, {"error": "not found"})
                self.send(200 if "ok" in res else 400, res)

        def serve():
            while not self.state.quit:
                try:
                    srv = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
                    srv.daemon_threads = True
                    self.log("web server on port", self.port)
                    srv.serve_forever()
                except OSError as e:
                    self.log("web server failed:", repr(e))
                    time.sleep(5)

        def watch_ip():
            while not self.state.quit:
                self.ip = local_ip()
                time.sleep(5)

        threading.Thread(target=serve, daemon=True).start()
        threading.Thread(target=watch_ip, daemon=True).start()


LOGIN_HTML = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Drum</title>
<style>body{background:#0e0e12;color:#ddd;font:16px system-ui,sans-serif;display:grid;place-items:center;height:100vh;margin:0}
form{background:#1a1a22;padding:28px;border-radius:12px;text-align:center;width:260px}
h1{color:#ff5a28;margin:0 0 6px;letter-spacing:2px}input{font-size:24px;width:180px;text-align:center;padding:8px;border-radius:8px;border:1px solid #444;background:#0e0e12;color:#fff;letter-spacing:6px}
button{margin-top:14px;font-size:16px;padding:10px 26px;border:0;border-radius:8px;background:#ff5a28;color:#111;font-weight:600}
p{color:#888;font-size:13px}.err{color:#ff7070}</style></head><body>
<form method=post action=/login><h1>DRUM</h1><p>Enter the PIN shown on the RG35XX</p><!--ERR-->
<input name=pin inputmode=numeric autocomplete=off autofocus><br><button>Open</button></form></body></html>"""

PAGE_HTML = r"""<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Drum</title>
<style>
:root{--bg:#0e0e12;--panel:#1a1a22;--line:#2c2c38;--txt:#ddd;--dim:#888;--acc:#ff5a28;--ok:#50e678}
*{box-sizing:border-box}body{background:var(--bg);color:var(--txt);font:15px system-ui,sans-serif;margin:0}
header{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:10px 12px;background:var(--panel);position:sticky;top:0;z-index:5}
header h1{font-size:18px;color:var(--acc);margin:0 8px 0 0;letter-spacing:2px}
.tabs button{background:none;border:0;color:var(--dim);font-size:15px;padding:6px 10px;border-radius:6px}
.tabs button.on{background:var(--line);color:#fff}
.status{margin-left:auto;display:flex;gap:10px;align-items:center;font-size:13px;color:var(--dim)}
.pill{padding:3px 8px;border-radius:10px;background:var(--line)}.pill.play{background:#1f4d2c;color:var(--ok)}.pill.ext{background:#163a52;color:#5cc8ff}
main{padding:12px}section{display:none}section.on{display:block}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.b{background:var(--line);color:#fff;border:0;border-radius:8px;padding:8px 12px;font-size:14px;display:inline-block;line-height:1.2}

.b.pri{background:var(--acc);color:#111;font-weight:600}.b:disabled{opacity:.4}
input[type=number]{width:72px;padding:7px;border-radius:8px;border:1px solid #444;background:var(--bg);color:#fff;font-size:14px}
select,input[type=text]{padding:7px;border-radius:8px;border:1px solid #444;background:var(--bg);color:#fff;font-size:14px}
.pats{display:flex;flex-wrap:wrap;gap:4px}.pats button{width:38px;height:34px;border:0;border-radius:6px;background:var(--line);color:#ccc;font-size:13px}
.pats button.cur{background:var(--acc);color:#111;font-weight:700}.pats button.q{outline:2px dashed var(--acc)}.pats button.has{color:#fff;box-shadow:inset 0 -3px 0 #666}
.gridwrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table.grid{border-collapse:separate;border-spacing:3px}
.grid th{position:sticky;left:0;background:var(--bg);text-align:left;font-size:12px;padding-right:6px;white-space:nowrap;cursor:pointer;z-index:2}
.grid td{width:30px;height:30px;min-width:30px;border-radius:5px;background:#22222b;cursor:pointer;position:relative}
.grid td.alt{background:#1a1a21}.grid td.ph{outline:2px solid #fff6}
.grid td.v1{opacity:1}.grid td.v2::after{content:"";position:absolute;inset:11px;background:#fff;border-radius:50%}
.grid tr.head td{background:none;height:16px;font-size:10px;color:var(--dim);text-align:center;cursor:default}
.hint{color:var(--dim);font-size:13px;margin:10px 0}
table.route{border-collapse:collapse;margin-top:8px}
.route th{font-size:12px;color:var(--dim);font-weight:500;padding:6px 6px;min-width:58px;max-width:110px;word-break:normal;overflow-wrap:break-word}
.route td{text-align:center;padding:8px}.route th.src{text-align:left;color:#fff;font-size:14px;white-space:nowrap}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#333;margin-right:6px}.dot.on{background:var(--ok)}
.chk{width:34px;height:34px;border-radius:7px;border:2px solid #5a5a68;background:#18181f;cursor:pointer}
.chk.on{background:var(--ok);border-color:var(--ok)}.self{color:#444}
.kitrow{display:grid;grid-template-columns:90px 1fr auto;gap:8px;align-items:center;padding:8px;border-bottom:1px solid var(--line)}
.kitrow .name{font-weight:600}.kitrow .file{color:var(--dim);font-size:13px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kitrow .acts{display:flex;gap:6px}.kitrow label.b{display:inline-block;cursor:pointer}
.kitrow input[type=file]{display:none}
#toast{position:fixed;left:50%;bottom:18px;transform:translateX(-50%);background:#333;color:#fff;padding:10px 16px;border-radius:8px;display:none;z-index:9}
.card{background:var(--panel);border-radius:10px;padding:12px;margin-bottom:12px}
.mixrow{display:grid;grid-template-columns:84px 1fr 38px auto;gap:10px;align-items:center;padding:6px 0;border-bottom:1px solid var(--line)}
.mixrow input[type=range]{width:100%}.mixrow .v{text-align:right;font-variant-numeric:tabular-nums}
.mixrow.master{font-weight:700}
.card h3{margin:0 0 10px;font-size:15px;color:#fff}
.chain{display:flex;flex-direction:column;gap:6px}
.link{display:grid;grid-template-columns:28px 1fr auto auto;gap:8px;align-items:center;padding:6px;border-radius:8px;background:#22222b}
.link.now{outline:2px solid var(--ok)}.link .b{padding:6px 9px}.link>span:last-child{white-space:nowrap}.link .n{color:var(--dim);font-size:13px;text-align:right}
.link select,.link input{font-size:14px}.link input{width:58px}
.saved{display:grid;grid-template-columns:1fr auto;gap:8px;align-items:center;padding:8px 0;border-bottom:1px solid var(--line)}
.warn{color:#ffc850;font-size:13px;margin:6px 0 0}
.tog{display:flex;gap:8px;align-items:center}.tog input{width:20px;height:20px}
a.b{text-decoration:none}
</style></head><body>
<header><h1>DRUM</h1>
<nav class=tabs><button data-t=pat class=on>Patterns</button><button data-t=songt>Song</button><button data-t=mixt>Mixer</button><button data-t=route>Routing</button><button data-t=kits>Kits</button></nav>
<div class=status><span id=bpm>BPM --</span><span id=clk class=pill>INT</span><span id=run class=pill>STOP</span></div></header>
<main>
<section id=pat class=on>
 <div class=bar><button class="b pri" id=play>Play / Stop</button>
  <label>BPM <input type=number id=bpmin min=40 max=300 step=1></label>
  <button class=b id=copy>Copy</button><button class=b id=paste>Paste</button><button class=b id=clear>Clear</button></div>
 <div class="bar pats" id=pats></div>
 <div class=gridwrap><table class=grid id=grid></table></div>
 <p class=hint>Tap a step: off → on → accent → off. Tap a drum name to hear it on the RG35XX. While playing, a new pattern starts at the next bar.</p>
</section>
<section id=songt>
 <div class=card><h3>Song</h3>
  <div class=bar><input type=text id=songname maxlength=24 placeholder="Song name"><button class="b pri" id=savesong>Save</button>
   <button class=b id=newsong>New song</button></div>
  <label class=tog><input type=checkbox id=songmode> Play the chain (song mode)</label>
  <p class=hint>Song mode follows the chain below, bar by bar, and loops at the end. On the RG35XX, Select+R1 switches it on and off.</p></div>
 <div class=card><h3>Chain <span class=hint id=bars></span></h3><div class=chain id=chain></div>
  <div class=bar style="margin-top:10px"><button class=b id=addlink>+ Add pattern</button></div></div>
 <div class=card><h3>Download</h3>
  <div class=bar><input type=text id=t5addr placeholder="t5seq.local" style="width:170px" aria-label="T5 address">
   <label class=tog><input type=checkbox id=t5load checked> load it</label><button class="b pri" id=sendt5>Send to T5</button></div>
  <p class=hint>Sends over Wi-Fi to the T5 (it needs the updated T5 firmware and its Wi-Fi on). If t5seq.local isn't found, use the IP address shown on the T5's Wi-Fi screen.</p>
  <div class=bar><a class=b href=/download/t5s>T5 song (.t5s)</a><a class=b href=/download/midi>MIDI file (.mid)</a><a class=b href=/download/json>Backup (.json)</a></div>
  <p class=hint id=t5info></p><div id=t5warn></div>
  <p class=hint>To use it on the T5: copy the .t5s file into the <b>songs</b> folder on the T5's SD card, then load it on the T5. The T5 has no song chain, so the chain's patterns become clips (scenes) 1–8 in order, on the DRUMS track.</p></div>
 <div class=card><h3>Saved songs on the RG35XX</h3><div id=savedlist></div>
  <div class=bar style="margin-top:10px"><label class=b>Upload a song (.json)<input type=file id=songup accept=".json,application/json" style="display:none"></label></div></div>
</section>
<section id=mixt>
 <p class=hint>Levels for the RG35XX's drums: 100 is normal, 0 is silent. They're saved with the song. The T5's DRUMS track volume also applies on top.</p>
 <div class=card><h3>Sound output</h3><select id=audioout style="width:100%"></select>
  <p class=hint>Where the RG35XX's drums play. If the chosen output is unplugged, the default is used until it's back.</p></div>
 <div class=card id=mixbox></div>
</section>
<section id=route>
 <p class=hint>Each row sends to the ticked columns. <b>DRUMS</b> plays that device's channel 10 notes and follows its clock. A green dot means the device is sending. <b>Play as drums</b> turns one of a device's channels into channel 10 everywhere, for keyboards that can't select channel 10.</p>
 <div id=routebox></div>
</section>
<section id=kits>
 <div class="card bar"><label>Kit <select id=kitsel></select></label><button class="b pri" id=usekit>Use this kit</button>
  <span class=hint id=activekit></span></div>
 <div class="card bar"><input type=text id=newkit placeholder="New kit name" maxlength=32>
  <label><input type=checkbox id=copykit checked> start from a copy of the selected kit</label><button class=b id=mkkit>Create</button></div>
 <div class=card id=kitfiles></div>
 <p class=hint>Upload WAV, OGG, FLAC or MP3. Each drum holds one sound; uploading replaces it. Changes to the kit in use take effect straight away.
  Pedal hat (note 44) and maracas (note 70) have no row on the pattern grid: they play when the T5 or a keyboard sends those notes. If a kit has no pedal hat, the closed hat plays instead.</p>
</section>
</main><div id=toast></div>
<script>
const COLS=["#ff5028","#ffaa28","#ffdc3c","#c8e650","#50dcc8","#3cb4ff","#ff5a96","#ff78be","#ffa0dc","#788cff","#be6eff","#dcdcdc"];
let S=null, rev=-1, light=null, kitView=null, busy=false;
const $=id=>document.getElementById(id);
function toast(t){const e=$('toast');e.textContent=t;e.style.display='block';clearTimeout(e._t);e._t=setTimeout(()=>e.style.display='none',2500)}
async function post(url,body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});
 if(r.status==401){location.reload();return}const j=await r.json().catch(()=>({}));if(j.error)toast(j.error);await full();return j}
async function full(){const r=await fetch('/api/full');if(r.status==401){location.reload();return}S=await r.json();rev=S.rev;render()}
async function poll(){try{const r=await fetch('/api/state');if(r.status==401){location.reload();return}light=await r.json();
 if(light.rev!=rev||light.current!=S.current||JSON.stringify(light.devices)!=JSON.stringify(S&&S.devices))await full();else live()}catch(e){}setTimeout(poll,250)}
document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{document.querySelectorAll('.tabs button,section').forEach(x=>x.classList.remove('on'));
 b.classList.add('on');$(b.dataset.t).classList.add('on')});
function live(){const L=light||S;if(!L)return;$('bpm').textContent='BPM '+(L.bpm?Math.round(L.bpm):'--');
 $('clk').textContent=L.external?'EXT (T5)':'INT';$('clk').className='pill'+(L.external?' ext':'');
 $('run').textContent=L.running?'PLAY':'STOP';$('run').className='pill'+(L.running?' play':'');
 document.querySelectorAll('#grid td.ph').forEach(t=>t.classList.remove('ph'));
 if(L.step>=0)document.querySelectorAll('#grid td[data-s="'+L.step+'"]').forEach(t=>t.classList.add('ph'));
 document.querySelectorAll('.dot').forEach(d=>d.classList.toggle('on',!!(L.activity||{})[d.dataset.n]));
 document.querySelectorAll('#pats button').forEach((b,i)=>{b.classList.toggle('cur',i==L.current);b.classList.toggle('q',i===L.queued)});
 if(S)liveSong()}
function render(){
 // patterns
 const pats=$('pats');pats.innerHTML='';S.patterns.forEach((p,i)=>{const b=document.createElement('button');b.textContent=i+1;
  if(p.some(r=>r.some(v=>v)))b.classList.add('has');b.onclick=()=>post('/api/pattern',{action:'select',p:i});pats.appendChild(b)});
 if(document.activeElement!==$('bpmin'))$('bpmin').value=Math.round(S.int_bpm);$('bpmin').disabled=S.external;$('paste').disabled=!S.has_clipboard;
 const g=$('grid'),pat=S.patterns[S.current];let h='<tr class=head><th></th>';for(let s=0;s<16;s++)h+='<td>'+(s%4==0?s/4+1:'')+'</td>';h+='</tr>';
 S.rows.forEach((row,r)=>{h+='<tr><th data-n="'+row[1]+'" style="color:'+COLS[r]+'">'+row[0]+'</th>';
  for(let s=0;s<16;s++){const v=pat[r][s];let st='';if(v)st='background:'+COLS[r]+(v==1?'99':'');
   h+='<td data-r="'+r+'" data-s="'+s+'" class="'+(Math.floor(s/4)%2?'alt ':'')+(v==2?'v2':'')+'" style="'+st+'"></td>'}h+='</tr>'});
 g.innerHTML=h;
 g.querySelectorAll('td[data-r]').forEach(td=>td.onclick=()=>{const r=+td.dataset.r,s=+td.dataset.s,v=(S.patterns[S.current][r][s]+1)%3;
  S.patterns[S.current][r][s]=v;render();post('/api/cell',{p:S.current,r,s,v})});
 g.querySelectorAll('th[data-n]').forEach(th=>th.onclick=()=>fetch('/api/audition',{method:'POST',body:JSON.stringify({note:+th.dataset.n})}));
 // routing
 const devs=S.devices,dsts=devs.concat(['DRUMS']);let rh='';
 if(!devs.length)rh='<p class=hint>No USB MIDI devices connected to the RG35XX.</p>';else{
  rh='<div class=gridwrap><table class=route><tr><th></th>'+dsts.map(d=>'<th>'+esc(d)+'</th>').join('')+'<th>Play as drums (ch '+S.drum_ch+')</th></tr>';
  devs.forEach(src=>{rh+='<tr><th class=src><span class=dot data-n="'+esc(src)+'"></span>'+esc(src)+'</th>';
   dsts.forEach(dst=>{if(dst==src)rh+='<td class=self>—</td>';else{const on=(S.routes[src]||[]).includes(dst);
    rh+='<td><button class="chk'+(on?' on':'')+'" data-src="'+esc(src)+'" data-dst="'+esc(dst)+'" data-on="'+(on?1:0)+'"></button></td>'}});
   const rm=S.remaps[src]||0;let o='<option value=0'+(rm?'':' selected')+'>off</option>';
   for(let c=1;c<=16;c++)if(c!=S.drum_ch)o+='<option value='+c+(c==rm?' selected':'')+'>channel '+c+'</option>';
   rh+='<td><select class=remap data-src="'+esc(src)+'">'+o+'</select></td></tr>'});
  rh+='</table></div>'}
 $('routebox').innerHTML=rh;
 document.querySelectorAll('.chk').forEach(b=>b.onclick=()=>post('/api/route',{src:b.dataset.src,dst:b.dataset.dst,on:b.dataset.on=='0'}));
 document.querySelectorAll('select.remap').forEach(sl=>sl.onchange=()=>post('/api/remap',{src:sl.dataset.src,ch:+sl.value}));
 // kits
 const ks=Object.keys(S.kits);if(!kitView||!S.kits[kitView])kitView=S.kit;const sel=$('kitsel');
 sel.innerHTML=ks.map(k=>'<option'+(k==kitView?' selected':'')+'>'+esc(k)+'</option>').join('');
 $('activekit').textContent='In use: '+S.kit;const files=S.kits[kitView]||[];let kh='<b>'+esc(kitView)+'</b>';
 const kitRows=S.rows.map((row,r)=>[row[0],row[1],COLS[r]]).concat([['PEDAL HAT',44,'#7ac8b8'],['MARACAS',70,'#c8c8c8']]);
 kitRows.forEach(([label,note,col])=>{const row=[label,note];const f=files.find(x=>x.split('_')[0]==String(row[1]));
  kh+='<div class=kitrow><span class=name style="color:'+col+'">'+row[0]+'</span><span class=file>'+(f?esc(f):'<i>empty</i>')+'</span><span class=acts>'+
  (f?'<button class=b data-play="'+esc(f)+'">▶</button>':'')+'<label class=b>Upload<input type=file accept=".wav,.ogg,.flac,.mp3,audio/*" data-note="'+row[1]+'"></label>'+
  (f?'<button class=b data-del="'+esc(f)+'">✕</button>':'')+'</span></div>'});
 $('kitfiles').innerHTML=kh;
 document.querySelectorAll('[data-play]').forEach(b=>b.onclick=()=>new Audio('/kitfile/'+encodeURIComponent(kitView)+'/'+encodeURIComponent(b.dataset.play)).play());
 document.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>{if(confirm('Remove '+b.dataset.del+'?'))post('/api/kit/delete_file',{kit:kitView,file:b.dataset.del})});
 document.querySelectorAll('#kitfiles input[type=file]').forEach(inp=>inp.onchange=async()=>{const f=inp.files[0];if(!f)return;toast('Uploading '+f.name+'…');
  const r=await fetch('/api/upload?kit='+encodeURIComponent(kitView)+'&note='+inp.dataset.note+'&name='+encodeURIComponent(f.name),{method:'POST',body:f});
  const j=await r.json().catch(()=>({}));toast(j.error||('Saved '+j.file));await full()});
 renderSong();renderMix();live()}
function renderSong(){
 if(document.activeElement!==$('songname'))$('songname').value=S.name;
 $('songmode').checked=S.song_mode;$('songmode').disabled=!S.song.length&&!S.song_mode;
 const opts=i=>S.patterns.map((p,j)=>'<option value='+j+(j==i?' selected':'')+'>Pattern '+(j+1)+(p.some(r=>r.some(v=>v))?'':' (empty)')+'</option>').join('');
 $('chain').innerHTML=S.song.length?S.song.map((l,i)=>'<div class=link data-i='+i+'><span class=n>'+(i+1)+'</span><select data-k=p>'+opts(l[0])+
  '</select><label>× <input type=number min=1 max=64 data-k=r value='+l[1]+'></label><span><button class=b data-mv=-1>↑</button> <button class=b data-mv=1>↓</button> <button class=b data-rm>✕</button></span></div>').join('')
  :'<p class=hint>Empty. Add patterns in the order they should play.</p>';
 const bars=S.song.reduce((a,l)=>a+l[1],0);$('bars').textContent=bars?'('+bars+' bars)':'';
 const sendChain=c=>post('/api/song/chain',{song:c});
 document.querySelectorAll('.link').forEach(el=>{const i=+el.dataset.i;
  el.querySelector('select').onchange=e=>{const c=S.song.map(x=>x.slice());c[i][0]=+e.target.value;sendChain(c)};
  el.querySelector('input').onchange=e=>{const c=S.song.map(x=>x.slice());c[i][1]=Math.max(1,Math.min(64,+e.target.value||1));sendChain(c)};
  el.querySelectorAll('[data-mv]').forEach(b=>b.onclick=()=>{const j=i+ +b.dataset.mv;if(j<0||j>=S.song.length)return;const c=S.song.map(x=>x.slice());[c[i],c[j]]=[c[j],c[i]];sendChain(c)});
  el.querySelector('[data-rm]').onclick=()=>{const c=S.song.map(x=>x.slice());c.splice(i,1);sendChain(c)}});
 t5addrInit();const ex=S.export;$('t5info').textContent=ex.clips.length?'Clips on the T5: '+ex.clips.map((p,i)=>(i+1)+' = pattern '+p).join(', '):'Nothing to export yet.';
 $('t5warn').innerHTML=ex.notes.map(n=>'<p class=warn>'+esc(n)+'</p>').join('');
 $('savedlist').innerHTML=S.saved_songs.length?S.saved_songs.map(n=>'<div class=saved><span>'+esc(n)+(n==S.name?' <span class=hint>(loaded)</span>':'')+
  '</span><span><button class=b data-load="'+esc(n)+'">Load</button> <a class=b href="/download/json?name='+encodeURIComponent(n)+'">⬇</a> <button class=b data-sdel="'+esc(n)+'">✕</button></span></div>').join('')
  :'<p class=hint>No saved songs yet.</p>';
 document.querySelectorAll('[data-load]').forEach(b=>b.onclick=()=>{if(confirm('Load '+b.dataset.load+'? Unsaved changes to '+S.name+' will be lost.'))post('/api/song/load',{name:b.dataset.load}).then(()=>toast('Loaded '+b.dataset.load))});
 document.querySelectorAll('[data-sdel]').forEach(b=>b.onclick=()=>{if(confirm('Delete '+b.dataset.sdel+' from the RG35XX?'))post('/api/song/delete',{name:b.dataset.sdel})});
 liveSong()}
function t5addrInit(){if(document.activeElement!==$('t5addr')&&!$('t5addr').value)$('t5addr').value=S.t5_address||''}
function renderAudio(){
 const sel=$('audioout');if(document.activeElement===sel)return;const A=S.audio||{outputs:[],wanted:'',current:''};
 const opts=[''].concat(A.outputs);if(A.wanted&&!opts.includes(A.wanted))opts.push(A.wanted);
 sel.innerHTML=opts.map(o=>'<option value="'+esc(o)+'"'+(o==A.wanted?' selected':'')+'>'+(o?esc(o):'Default (system output)')+
  (o&&o==A.wanted&&A.current!=o?' – not found, using default':'')+'</option>').join('');
 sel.onchange=()=>{sel.blur();post('/api/audio',{output:sel.value})}}
function renderMix(){
 renderAudio();
 const box=$('mixbox');if(box.contains(document.activeElement)&&document.activeElement.type=='range')return;
 const rows=[['MASTER',-1,'#ffffff',S.mix.master]].concat(S.rows.map((r,i)=>[r[0],i,COLS[i],S.mix.rows[i]]));
 box.innerHTML=rows.map(([n,i,c,v])=>'<div class="mixrow'+(i<0?' master':'')+'"><span style="color:'+c+'">'+n+'</span><input type=range min=0 max=127 value='+v+
  ' data-row='+i+'><span class=v>'+v+'</span><span>'+(i>=0?'<button class=b data-hear='+S.rows[i][1]+'>▶</button>':'<button class=b style="visibility:hidden" tabindex=-1>▶</button>')+'<button class=b data-reset='+i+'>100</button></span></div>').join('');
 box.querySelectorAll('input[type=range]').forEach(el=>{el.oninput=()=>el.nextElementSibling.textContent=el.value;
  el.onchange=()=>{el.blur();post('/api/mix',{row:+el.dataset.row,vol:+el.value})}});
 box.querySelectorAll('[data-reset]').forEach(b=>b.onclick=()=>post('/api/mix',{row:+b.dataset.reset,vol:100}));
 box.querySelectorAll('[data-hear]').forEach(b=>b.onclick=()=>fetch('/api/audition',{method:'POST',body:JSON.stringify({note:+b.dataset.hear})}))}
function liveSong(){const L=light||S;document.querySelectorAll('.link').forEach(el=>el.classList.toggle('now',L.song_mode&&L.running&&+el.dataset.i==L.song_pos))}
function esc(s){return String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
$('play').onclick=()=>post('/api/transport',{});
$('bpmin').onchange=e=>post('/api/tempo',{bpm:+e.target.value});
$('copy').onclick=()=>post('/api/pattern',{action:'copy',p:S.current}).then(()=>toast('Pattern '+(S.current+1)+' copied'));
$('paste').onclick=()=>post('/api/pattern',{action:'paste',p:S.current});
$('clear').onclick=()=>{if(confirm('Clear pattern '+(S.current+1)+'?'))post('/api/pattern',{action:'clear',p:S.current})};
$('kitsel').onchange=e=>{kitView=e.target.value;render()};
$('usekit').onclick=()=>post('/api/kit/select',{kit:kitView}).then(()=>toast('Now using '+kitView));
$('mkkit').onclick=()=>{const n=$('newkit').value.trim();if(!n)return;post('/api/kit/new',{kit:n,copy_from:$('copykit').checked?kitView:null}).then(j=>{if(j&&j.ok){kitView=n;$('newkit').value='';render();toast('Kit '+n+' created')}})};
$('savesong').onclick=()=>{const n=$('songname').value.trim();if(!n)return toast('Give the song a name');
 if(S.saved_songs.includes(n.toUpperCase())&&n.toUpperCase()!=S.name&&!confirm('Replace the saved song '+n.toUpperCase()+'?'))return;
 post('/api/song/save',{name:n}).then(j=>j&&j.ok&&toast('Saved '+n.toUpperCase()))};
$('sendt5').onclick=async()=>{const b=$('sendt5');b.disabled=true;toast('Sending to the T5…');
 const r=await fetch('/api/song/send_t5',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({address:$('t5addr').value.trim()||'t5seq.local',load:$('t5load').checked})});
 const j=await r.json().catch(()=>({}));b.disabled=false;toast(j.error||j.message);await full()};
$('newsong').onclick=()=>{if(confirm('Start a new song? This clears all 16 patterns and the chain (saved songs are kept).'))post('/api/song/new',{})};
$('songmode').onchange=e=>post('/api/song/mode',{on:e.target.checked});
$('addlink').onclick=()=>post('/api/song/chain',{song:S.song.concat([[S.current,1]])});
$('songup').onchange=async e=>{const f=e.target.files[0];if(!f)return;const r=await fetch('/api/song/upload?name='+encodeURIComponent(f.name),{method:'POST',body:f});
 const j=await r.json().catch(()=>({}));toast(j.error||('Uploaded as '+j.name));e.target.value='';await full()};
full().then(poll);
</script></body></html>"""
