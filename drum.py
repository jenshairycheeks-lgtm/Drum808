#!/usr/bin/env python3
"""
Drum v3 - drum machine, pattern editor and USB MIDI hub for the RG35XX family,
on ROCKNIX or muOS.

* USB MIDI: on ROCKNIX the kernel's USB MIDI driver owns the devices, so they are
  read and written through ALSA raw MIDI (/dev/snd/midiC*D0). On muOS, whose kernel
  has no USB MIDI driver, they are read directly through usbfs. Works with the T5
  and the FM-1 on a powered hub either way.
* Audio output is selectable (Mixer page / web page), e.g. the RG35XX's own
  speaker or the FM-1 as a USB sound card on ROCKNIX.
* Hub: everything from the controller (T5) goes to the other devices (FM-1),
  and everything from the other devices goes back to the controller.
  Raw USB-MIDI packets are forwarded, so SysEx passes through untouched.
* Drums: its own 16-step patterns, locked to the T5's MIDI clock and
  start/stop, with an internal tempo when there is no clock. Channel 10 notes
  from the T5 also play, so you can layer.
"""
import os, sys, glob, time, json, fcntl, ctypes, errno, select, subprocess, threading, traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
_log = open(os.path.join(APP_DIR, "drum.log"), "w")
_log_lock = threading.Lock()

def log(*a):
    with _log_lock:
        _log.write(time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a) + "\n")
        _log.flush()

# ================================================================ config
CONFIG = {"midi_channel": "10", "kit": "808", "controller_match": "T5",
          "forward_drum_channel": "no", "default_bpm": "120", "web_port": "8080"}

def load_config():
    try:
        for line in open(os.path.join(APP_DIR, "config.ini")):
            line = line.split("#")[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                CONFIG[k.strip().lower()] = v.strip()
    except FileNotFoundError:
        pass
    ch = CONFIG["midi_channel"].lower()
    CONFIG["channel_index"] = None if ch in ("all", "omni", "0") else int(ch) - 1
    CONFIG["fwd_drums"] = CONFIG["forward_drum_channel"].lower() in ("yes", "true", "1", "on")
    log("config:", CONFIG)

# ================================================================ SDL via ctypes
def load_lib(names):
    for n in names:
        for d in ("/usr/lib/", "/usr/lib64/", ""):
            try:
                return ctypes.CDLL(d + n)
            except OSError:
                continue
    raise OSError("cannot load any of %s" % names)

SDL = load_lib(["libSDL2-2.0.so.0", "libSDL2.so"])
MIX = load_lib(["libSDL2_mixer-2.0.so.0", "libSDL2_mixer.so"])
vp, i32, u32, u8 = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_uint8

class Rect(ctypes.Structure):
    _fields_ = [("x", i32), ("y", i32), ("w", i32), ("h", i32)]

def sig(lib, name, res, *args):
    f = getattr(lib, name); f.restype = res; f.argtypes = list(args); return f

SDL_Init = sig(SDL, "SDL_Init", i32, u32)
SDL_GetError = sig(SDL, "SDL_GetError", ctypes.c_char_p)
SDL_SetHint = sig(SDL, "SDL_SetHint", i32, ctypes.c_char_p, ctypes.c_char_p)
SDL_CreateWindow = sig(SDL, "SDL_CreateWindow", vp, ctypes.c_char_p, i32, i32, i32, i32, u32)
SDL_CreateRenderer = sig(SDL, "SDL_CreateRenderer", vp, vp, i32, u32)
SDL_RenderSetLogicalSize = sig(SDL, "SDL_RenderSetLogicalSize", i32, vp, i32, i32)
SDL_SetRenderDrawColor = sig(SDL, "SDL_SetRenderDrawColor", i32, vp, u8, u8, u8, u8)
SDL_RenderClear = sig(SDL, "SDL_RenderClear", i32, vp)
SDL_RenderFillRect = sig(SDL, "SDL_RenderFillRect", i32, vp, ctypes.POINTER(Rect))
SDL_RenderFillRects = sig(SDL, "SDL_RenderFillRects", i32, vp, ctypes.POINTER(Rect), i32)
SDL_RenderPresent = sig(SDL, "SDL_RenderPresent", None, vp)
SDL_PollEvent = sig(SDL, "SDL_PollEvent", i32, vp)
SDL_Delay = sig(SDL, "SDL_Delay", None, u32)
SDL_NumJoysticks = sig(SDL, "SDL_NumJoysticks", i32)
SDL_JoystickOpen = sig(SDL, "SDL_JoystickOpen", vp, i32)
SDL_ShowCursor = sig(SDL, "SDL_ShowCursor", i32, i32)
SDL_RWFromFile = sig(SDL, "SDL_RWFromFile", vp, ctypes.c_char_p, ctypes.c_char_p)
SDL_Quit = sig(SDL, "SDL_Quit", None)
SDL_InitSubSystem = sig(SDL, "SDL_InitSubSystem", i32, u32)
SDL_QuitSubSystem = sig(SDL, "SDL_QuitSubSystem", None, u32)
SDL_GetCurrentAudioDriver = sig(SDL, "SDL_GetCurrentAudioDriver", ctypes.c_char_p)
SDL_GetNumAudioDevices = sig(SDL, "SDL_GetNumAudioDevices", i32, i32)
SDL_GetAudioDeviceName = sig(SDL, "SDL_GetAudioDeviceName", ctypes.c_char_p, i32, i32)
Mix_OpenAudio = sig(MIX, "Mix_OpenAudio", i32, i32, ctypes.c_uint16, i32, i32)
Mix_AllocateChannels = sig(MIX, "Mix_AllocateChannels", i32, i32)
Mix_LoadWAV_RW = sig(MIX, "Mix_LoadWAV_RW", vp, vp, i32)
Mix_PlayChannelTimed = sig(MIX, "Mix_PlayChannelTimed", i32, i32, vp, i32, i32)
Mix_Volume = sig(MIX, "Mix_Volume", i32, i32, i32)
Mix_HaltChannel = sig(MIX, "Mix_HaltChannel", i32, i32)
Mix_GetChunk = sig(MIX, "Mix_GetChunk", vp, i32)
Mix_CloseAudio = sig(MIX, "Mix_CloseAudio", None)
Mix_FreeChunk = sig(MIX, "Mix_FreeChunk", None, vp)
try:
    Mix_OpenAudioDevice = sig(MIX, "Mix_OpenAudioDevice", i32, i32, ctypes.c_uint16, i32, i32, ctypes.c_char_p, i32)
except AttributeError:            # very old SDL2_mixer: default output only
    Mix_OpenAudioDevice = None

SDL_QUIT, SDL_KEYDOWN, SDL_KEYUP = 0x100, 0x300, 0x301
SDL_JOYAXISMOTION, SDL_JOYHATMOTION = 0x600, 0x602
SDL_JOYBUTTONDOWN, SDL_JOYBUTTONUP, SDL_JOYDEVICEADDED = 0x603, 0x604, 0x605
SDL_AUDIODEVICEADDED, SDL_AUDIODEVICEREMOVED = 0x1100, 0x1101
SDL_INIT_AUDIO, SDL_INIT_VIDEO, SDL_INIT_JOYSTICK = 0x10, 0x20, 0x200
AUDIO_S16LSB, SDLK_ESCAPE = 0x8010, 27

# ================================================================ sounds
ALIASES = {35: 36, 40: 38, 43: 41, 47: 45, 50: 48, 51: 49, 52: 49, 53: 49,
           55: 49, 57: 49, 59: 49, 54: 70, 69: 70, 76: 75, 77: 75, 44: 42}

class Sounds:
    def __init__(self):
        self.chunks, self.open_hat_channel = {}, -1
        self.gain = 1.0          # from MIDI volume (CC 7) on the drum channel; 100 = normal
        self.mixer = None        # the Sequencer: master_vol and row_vols (0-127, 100 = normal)
        self.lock = threading.Lock()

    def set_cc_volume(self, value):
        # 100 (the MIDI default) is the normal level; 0 is silent; 127 is a little louder
        self.gain = (value / 100.0) ** 1.5

    def load_kit(self, kit):
        chunks = {}
        folder = os.path.join(APP_DIR, "kits", kit)
        for path in sorted(glob.glob(os.path.join(folder, "*"))):
            if not path.lower().endswith((".wav", ".ogg", ".flac", ".mp3")):
                continue
            try:
                note = int(os.path.basename(path).split("_")[0])
            except ValueError:
                continue
            chunk = Mix_LoadWAV_RW(SDL_RWFromFile(path.encode(), b"rb"), 1)
            if chunk: chunks[note] = chunk
            else: log("failed to load", path, SDL_GetError())
        for src, dst in ALIASES.items():
            if src not in chunks and dst in chunks:
                chunks[src] = chunks[dst]
        with self.lock:
            self.chunks, self.open_hat_channel = chunks, -1
        log("kit", kit, "notes:", sorted(chunks))

    def play(self, note, velocity):
        chunk = self.chunks.get(note)
        if not chunk:
            return False
        factor = self.gain
        mx = self.mixer
        if mx is not None:
            row = NOTE_TO_ROW.get(note)
            rv = mx.row_vols[row] if row is not None else 100
            factor *= (rv / 100.0) ** 1.5 * (mx.master_vol / 100.0) ** 1.5
        if factor <= 0:
            return True
        with self.lock:
            if note in (42, 44) and self.open_hat_channel >= 0:   # hats choke the open hat
                if Mix_GetChunk(self.open_hat_channel) == self.chunks.get(46):
                    Mix_HaltChannel(self.open_hat_channel)
                self.open_hat_channel = -1
            ch = Mix_PlayChannelTimed(-1, chunk, 0, -1)
            if ch >= 0:
                Mix_Volume(ch, max(1, min(128, int(128 * (velocity / 127.0) ** 1.3 * factor))))
                if note == 46: self.open_hat_channel = ch
        return True


# ================================================================ audio output
AUDIO_PATH = os.path.join(APP_DIR, "audio.json")      # {"output": ""} - "" = system default

def init_audio_subsystem():
    """Prefer PipeWire / PulseAudio (ROCKNIX), so outputs have readable names and
    can be switched; otherwise SDL's own choice (muOS)."""
    if os.environ.get("SDL_AUDIODRIVER"):
        candidates = [os.environ["SDL_AUDIODRIVER"]]
    else:
        candidates = ["pipewire", "pulseaudio", None]
    for drv in candidates:
        if drv: os.environ["SDL_AUDIODRIVER"] = drv
        else: os.environ.pop("SDL_AUDIODRIVER", None)
        if SDL_InitSubSystem(SDL_INIT_AUDIO) == 0:
            log("audio driver:", (SDL_GetCurrentAudioDriver() or b"?").decode())
            return True
        log("audio driver", drv or "default", "failed:", SDL_GetError())
    return False

def full_volume_usb_cards(cards):
    """USB sound cards (the FM-1) start with their own volume at 0. PipeWire does the
    volume in software (see rocknix/52-drum.conf), so set the card itself to full."""
    for n in cards:
        try:
            subprocess.run(["amixer", "-q", "-c", str(n), "sset", "PCM", "100%"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            log("USB sound card", n, "volume set to 100%")
        except Exception as e:
            log("amixer for card", n, "failed:", repr(e))

def usb_sound_cards():
    out = set()
    for p in glob.glob("/proc/asound/card*/usbid"):
        try: out.add(int(p.split("/")[3][4:]))
        except ValueError: pass
    return out

class AudioOut:
    """Which output the drums play through. The choice is remembered; if that output
    isn't there (FM-1 unplugged) the system default is used until it comes back."""
    def __init__(self, sounds, state):
        self.sounds, self.state = sounds, state
        self.wanted = ""            # saved choice, "" = default
        self.current = None         # name actually open ("" = default), None = closed
        self.outputs = []           # names SDL can see right now
        self.request = None         # set from the web thread, applied on the main thread
        self.rev = 0
        self.cards = set()
        self.next_check = 0.0
        try:
            self.wanted = str(json.load(open(AUDIO_PATH)).get("output", ""))
        except Exception:
            pass

    def list_outputs(self):
        names = []
        for i in range(max(0, SDL_GetNumAudioDevices(0))):
            n = SDL_GetAudioDeviceName(i, 0)
            if n:
                n = n.decode(errors="replace")
                if n not in names: names.append(n)
        return names

    def choices(self):
        """For the Mixer page: default first, then the outputs (plus the saved one if missing)."""
        out = [""] + self.outputs
        if self.wanted and self.wanted not in out: out.append(self.wanted)
        return out

    def _open(self, name):
        dev = name.encode() if name else None
        for chunk in (256, 512, 1024):
            if Mix_OpenAudioDevice is not None:
                ok = Mix_OpenAudioDevice(44100, AUDIO_S16LSB, 2, chunk, dev, 0) == 0
            else:
                ok = dev is None and Mix_OpenAudio(44100, AUDIO_S16LSB, 2, chunk) == 0
            if ok:
                log("audio open:", name or "default", "buffer", chunk)
                return True
            log("opening", name or "default", "buffer", chunk, "failed:", SDL_GetError())
        return False

    def open(self, name):
        """(Re)open the mixer on an output and reload the kit for it."""
        snd = self.sounds
        if self.current is not None:
            with snd.lock:
                Mix_HaltChannel(-1)
                old, snd.chunks, snd.open_hat_channel = snd.chunks, {}, -1
            Mix_CloseAudio()
            for c in set(old.values()):
                Mix_FreeChunk(c)
            self.current = None
        if not self._open(name):
            if not name or not self._open(""):
                return False
            name = ""
        self.current = name
        Mix_AllocateChannels(32)
        snd.load_kit(CONFIG["kit"])
        self.rev += 1
        return True

    def choose(self, name):
        """Main thread only. Remembers the choice and switches to it."""
        self.wanted = name or ""
        try:
            with open(AUDIO_PATH + ".tmp", "w") as f:
                json.dump({"output": self.wanted}, f); f.flush(); os.fsync(f.fileno())
            os.replace(AUDIO_PATH + ".tmp", AUDIO_PATH)
        except OSError as e:
            log("could not save audio choice:", repr(e))
        self.next_check = 0.0
        self.check(force=True)

    def check(self, force=False):
        """Main thread, called every frame: applies web requests, notices plugging and
        unplugging, and keeps the remembered output in use when it's there."""
        if self.request is not None:
            name, self.request = self.request, None
            return self.choose(name)
        now = time.time()
        if not force and now < self.next_check:
            return
        self.next_check = now + 1.0
        cards = usb_sound_cards()
        new_cards = cards - self.cards
        self.cards = cards
        if new_cards:
            full_volume_usb_cards(new_cards)
        outs = self.list_outputs()
        if outs != self.outputs:
            self.outputs = outs
            self.rev += 1
            log("audio outputs:", outs)
        target = self.wanted if self.wanted in outs else ""
        if target != self.current or self.current is None:
            if self.open(target):
                if target == self.wanted or not self.wanted:
                    self.state.say("SOUND: " + (target or "DEFAULT").upper()[:30])
                else:
                    self.state.say("%s NOT FOUND - DEFAULT OUTPUT" % self.wanted.upper()[:20])

    def label(self, name):
        return name if name else "DEFAULT"

# ================================================================ drum rows
ROWS = [("KICK", 36), ("SNARE", 38), ("CLAP", 39), ("RIM", 37), ("C HAT", 42), ("O HAT", 46),
        ("LO TOM", 41), ("MID TOM", 45), ("HI TOM", 48), ("CYMBAL", 49), ("COWBELL", 56), ("CLAVES", 75)]
ROW_COLOURS = [(255, 80, 40), (255, 170, 40), (255, 220, 60), (200, 230, 80), (80, 220, 200), (60, 180, 255),
               (255, 90, 150), (255, 120, 190), (255, 160, 220), (120, 140, 255), (190, 110, 255), (220, 220, 220)]
NOTE_TO_ROW = {n: i for i, (_, n) in enumerate(ROWS)}
for _s, _d in ALIASES.items():
    if _d in NOTE_TO_ROW: NOTE_TO_ROW.setdefault(_s, NOTE_TO_ROW[_d])
NOTE_TO_ROW.setdefault(70, NOTE_TO_ROW[75])
STEPS, NUM_PATTERNS = 16, 16
VEL_NORMAL, VEL_ACCENT = 100, 127

# ================================================================ sequencer
def clean_name(name):
    """Song names: capitals, digits, space, - and _ (what the T5 can show), max 24."""
    out = "".join(c for c in str(name).upper() if c.isalnum() and c.isascii() or c in " -_")
    return " ".join(out.split())[:24]

class Sequencer:
    """Patterns + playback. Driven by the T5's clock when present, else internal."""
    def __init__(self, sounds, state):
        self.sounds, self.state = sounds, state
        self.path = os.path.join(APP_DIR, "patterns.json")
        self.patterns = [[[0] * STEPS for _ in ROWS] for _ in range(NUM_PATTERNS)]
        self.current, self.queued = 0, None
        self.step = -1                     # last step played
        self.bpm = float(CONFIG["default_bpm"])
        self.int_running = False
        self.ext_running = False
        self.ext_tick = 0
        self.last_clock = 0.0
        self.clock_times = []
        self.ext_bpm = None
        self.dirty_at = None
        self.rev = 0
        self.name = "UNTITLED"
        self.song = []                     # chain: [[pattern index, repeats], ...]
        self.song_mode = False
        self.song_pos, self.song_rep, self.song_fresh = 0, 0, True
        self.master_vol = 100              # mixer levels, 0-127 (100 = normal)
        self.row_vols = [100] * len(ROWS)
        self.lock = threading.RLock()
        self.load()

    # ---- storage
    def to_dict(self):
        return {"format": "drum-song", "version": 1, "name": self.name, "bpm": self.bpm,
                "current": self.current, "patterns": self.patterns,
                "song": self.song, "song_mode": self.song_mode,
                "master_volume": self.master_vol, "row_volumes": self.row_vols}

    def from_dict(self, data):
        pats = [[[0] * STEPS for _ in ROWS] for _ in range(NUM_PATTERNS)]
        for p, pat in enumerate(data.get("patterns", [])[:NUM_PATTERNS]):
            for r, row in enumerate(pat[:len(ROWS)]):
                pats[p][r] = [max(0, min(2, int(v))) for v in (list(row) + [0] * STEPS)[:STEPS]]
        song = []
        for item in data.get("song", [])[:64]:
            song.append([int(item[0]) % NUM_PATTERNS, max(1, min(64, int(item[1])))])
        with self.lock:
            self.patterns, self.song = pats, song
            self.bpm = max(40.0, min(300.0, float(data.get("bpm", self.bpm))))
            self.current = int(data.get("current", 0)) % NUM_PATTERNS
            self.queued = None
            self.song_mode = bool(data.get("song_mode", False)) and bool(song)
            self.name = clean_name(data.get("name", "UNTITLED")) or "UNTITLED"
            self.song_fresh = True
            self.master_vol = max(0, min(127, int(data.get("master_volume", 100))))
            rv = [max(0, min(127, int(v))) for v in data.get("row_volumes", [])[:len(ROWS)]]
            self.row_vols = rv + [100] * (len(ROWS) - len(rv))
        self.touched()

    def load(self):
        try:
            self.from_dict(json.load(open(self.path)))
            self.dirty_at = None
            log("patterns loaded")
        except FileNotFoundError:
            self.patterns[0][0] = [2, 0, 0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 1, 0, 0, 0]   # a starter beat
            self.patterns[0][1] = [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0]
            self.patterns[0][4] = [1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0]
        except Exception as e:
            log("pattern load failed:", repr(e))

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.to_dict(), f)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self.dirty_at = None

    def touched(self):
        self.dirty_at = time.time()
        self.rev += 1

    # ---- clock state
    def external(self):
        return time.time() - self.last_clock < 0.5

    def running(self):
        return self.ext_running if self.external() else self.int_running

    def display_bpm(self):
        return self.ext_bpm if self.external() and self.ext_bpm else self.bpm

    # ---- playback
    def play_step(self, step):
        with self.lock:
            if step == 0 and self.song_mode and self.song:
                if self.song_fresh:
                    self.song_pos, self.song_rep, self.song_fresh = 0, 0, False
                else:
                    self.song_rep += 1
                    if self.song_rep >= self.song[self.song_pos % len(self.song)][1]:
                        self.song_pos, self.song_rep = (self.song_pos + 1) % len(self.song), 0
                self.song_pos %= len(self.song)
                nxt = self.song[self.song_pos][0]
                if nxt != self.current:
                    self.current = nxt
                    self.rev += 1
                self.queued = None
            elif step == 0 and self.queued is not None:
                self.current, self.queued = self.queued, None
                self.rev += 1
            self.step = step
            pat = self.patterns[self.current]
        now = time.time()
        for r, (_, note) in enumerate(ROWS):
            v = pat[r][step]
            if v:
                vel = VEL_ACCENT if v == 2 else VEL_NORMAL
                if self.sounds.play(note, vel):
                    self.state.flash[note] = (now, vel)

    def on_clock(self):
        now = time.time()
        self.last_clock = now
        self.clock_times.append(now)
        if len(self.clock_times) > 97: self.clock_times.pop(0)
        if len(self.clock_times) >= 25:
            span = self.clock_times[-1] - self.clock_times[0]
            if span > 0: self.ext_bpm = 60.0 * (len(self.clock_times) - 1) / 24.0 / span
        if self.ext_running:
            if self.ext_tick % 6 == 0:                 # 6 clocks = one 16th note
                self.play_step((self.ext_tick // 6) % STEPS)
            self.ext_tick += 1

    def on_start(self):
        self.song_fresh = True
        self.ext_running, self.ext_tick, self.int_running = True, 0, False
        self.last_clock = time.time()

    def on_continue(self):
        self.ext_running = True
        self.last_clock = time.time()

    def on_stop(self):
        self.ext_running = False
        self.song_fresh = True
        self.step = -1

    def toggle_internal(self):
        if self.external():
            return False
        self.int_running = not self.int_running
        self.song_fresh = True
        if not self.int_running: self.step = -1
        return True

    def internal_thread(self):
        next_t, step = None, 0
        while not self.state.quit:
            if not self.int_running or self.external():
                next_t, step = None, 0
                time.sleep(0.005)
                continue
            now = time.perf_counter()
            if next_t is None:
                next_t = now
            if now >= next_t:
                self.play_step(step)
                step = (step + 1) % STEPS
                next_t += 60.0 / self.bpm / 4.0
                if next_t < now: next_t = now        # fell behind: resync
            else:
                wait = next_t - now
                time.sleep(wait - 0.002 if wait > 0.003 else 0.0005)

# ================================================================ USB MIDI hub (usbfs)
USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RELEASEINTERFACE = 0x80045510
USBDEVFS_BULK = 0xC0185502

class BulkTransfer(ctypes.Structure):
    _fields_ = [("ep", ctypes.c_uint), ("len", ctypes.c_uint),
                ("timeout", ctypes.c_uint), ("data", ctypes.c_void_p)]

def rd(path, default=""):
    try:
        with open(path) as f: return f.read().strip()
    except Exception:
        return default

def scan_midi_devices():
    found = []
    for dev in sorted(glob.glob("/sys/bus/usb/devices/*:*")):
        if rd(dev + "/bInterfaceClass") != "01" or rd(dev + "/bInterfaceSubClass") != "03":
            continue
        ep_in = ep_out = None
        for ep in glob.glob(dev + "/ep_*"):
            if rd(ep + "/type").lower() not in ("bulk", "interrupt"): continue
            addr = int(os.path.basename(ep)[3:], 16)
            if rd(ep + "/direction") == "in": ep_in = addr
            elif rd(ep + "/direction") == "out": ep_out = addr
        parent = os.path.join(os.path.dirname(dev), os.path.basename(dev).split(":")[0])
        info = {"key": "%s#%s" % (parent, rd(parent + "/devnum")), "parent": parent,
                "name": rd(parent + "/product", "USB MIDI"),
                "ifnum": int(rd(dev + "/bInterfaceNumber", "0"), 16),
                "ep_in": ep_in, "ep_out": ep_out, "rawmidi": None}
        if os.path.exists(dev + "/driver"):
            # a kernel driver owns it (ROCKNIX): use its ALSA raw MIDI device instead
            info["rawmidi"] = rawmidi_for(parent)
            if not info["rawmidi"]:
                continue            # driver still setting up; try again next scan
        found.append(info)
    return found

def rawmidi_for(parent):
    """/dev/snd/midiC<card>D0 for the ALSA card that belongs to this USB device."""
    want = os.path.realpath(parent)
    for card in glob.glob("/sys/class/sound/card*"):
        if os.path.dirname(os.path.realpath(card + "/device")) == want:
            path = "/dev/snd/midiC%sD0" % card.rsplit("card", 1)[1]
            if os.path.exists(path):
                return path
    return None

# USB-MIDI packet <-> MIDI byte stream (raw MIDI devices speak bytes)
CIN_LEN = {0x2: 2, 0x3: 3, 0x4: 3, 0x5: 1, 0x6: 2, 0x7: 3, 0x8: 3, 0x9: 3,
           0xA: 3, 0xB: 3, 0xC: 2, 0xD: 2, 0xE: 3, 0xF: 1}

def packets_to_bytes(data):
    out = bytearray()
    for i in range(0, len(data) - 3, 4):
        n = CIN_LEN.get(data[i] & 0x0F)
        if n: out += data[i + 1:i + 1 + n]
    return bytes(out)

class MidiParser:
    """MIDI bytes -> 4-byte USB-MIDI packets (cable 0), with running status and SysEx."""
    def __init__(self):
        self.cur, self.need, self.buf = 0, 0, []
        self.sysex = None

    def feed(self, data):
        out = bytearray()
        for b in data:
            if b >= 0xF8:                                   # realtime: clock, start, stop...
                out += bytes([0x0F, b, 0, 0]); continue
            if b == 0xF0:
                self.sysex, self.cur = [0xF0], 0; continue
            if b == 0xF7:
                if self.sysex is not None:
                    self.sysex.append(0xF7)
                    n = len(self.sysex)
                    out += bytes([0x04 + n] + self.sysex + [0] * (3 - n))
                self.sysex = None; continue
            if b & 0x80:
                self.sysex = None
                if b >= 0xF0:                               # system common
                    if b == 0xF6: out += bytes([0x05, b, 0, 0]); self.cur = 0
                    elif b in (0xF1, 0xF3): self.cur, self.need, self.buf = b, 1, []
                    elif b == 0xF2: self.cur, self.need, self.buf = b, 2, []
                    else: self.cur = 0
                    continue
                self.cur, self.buf = b, []
                self.need = 1 if (b & 0xF0) in (0xC0, 0xD0) else 2
                continue
            if self.sysex is not None:                      # SysEx data, 3 bytes a packet
                self.sysex.append(b)
                if len(self.sysex) == 3:
                    out += bytes([0x04] + self.sysex); self.sysex = []
                continue
            if not self.cur:
                continue
            self.buf.append(b)
            if len(self.buf) == self.need:
                st = self.cur
                cin = (0x02 if self.need == 1 else 0x03) if st >= 0xF0 else st >> 4
                out += bytes([cin, st] + self.buf + [0] * (2 - self.need))
                self.buf = []
                if st >= 0xF0: self.cur = 0                 # no running status for these
        return bytes(out)

class RawMidiPort:
    """A USB MIDI device through the kernel driver (ALSA raw MIDI)."""
    def __init__(self, info):
        self.info, self.name = info, info["name"]
        self.is_controller = CONFIG["controller_match"].lower() in self.name.lower()
        self.fd = os.open(info["rawmidi"], os.O_RDWR | os.O_NONBLOCK)
        self.parser = MidiParser()
        self.wlock = threading.Lock()
        self.alive = True

    def read(self):
        r, _, _ = select.select([self.fd], [], [], 0.1)
        if not r:
            return b""
        try:
            data = os.read(self.fd, 512)
        except BlockingIOError:
            return b""
        if not data:
            raise OSError(errno.ENODEV, "device gone")
        return self.parser.feed(data)

    def write(self, data):
        if not self.alive or not data:
            return
        out = packets_to_bytes(data)
        with self.wlock:
            deadline = time.time() + 0.2
            while out and time.time() < deadline:
                try:
                    out = out[os.write(self.fd, out):]
                except BlockingIOError:
                    select.select([], [self.fd], [], 0.02)
                except OSError as e:
                    log("write to", self.name, "failed:", repr(e))
                    return

    def close(self):
        self.alive = False
        try: os.close(self.fd)
        except Exception: pass

def open_port(info):
    return RawMidiPort(info) if info.get("rawmidi") else Port(info)

class Port:
    def __init__(self, info):
        self.info, self.name = info, info["name"]
        self.is_controller = CONFIG["controller_match"].lower() in self.name.lower()
        bus, devn = int(rd(info["parent"] + "/busnum")), int(rd(info["parent"] + "/devnum"))
        path = "/dev/bus/usb/%03d/%03d" % (bus, devn)
        if not os.path.exists(path):
            path = "/tmp/drum_usb_%d_%d" % (bus, devn)
            try: os.remove(path)
            except OSError: pass
            os.mknod(path, 0o600 | 0o020000, os.makedev(189, (bus - 1) * 128 + (devn - 1)))
        self.fd = os.open(path, os.O_RDWR)
        fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, ctypes.c_uint(info["ifnum"]))
        self.wlock = threading.Lock()
        self.wbuf = ctypes.create_string_buffer(512)
        self.rbuf = ctypes.create_string_buffer(512)
        self.alive = True

    def read(self):
        x = BulkTransfer(self.info["ep_in"], 512, 100, ctypes.cast(self.rbuf, ctypes.c_void_p))
        try:
            n = fcntl.ioctl(self.fd, USBDEVFS_BULK, x)
        except OSError as e:
            if e.errno in (errno.ETIMEDOUT, errno.ETIME, errno.EAGAIN):
                return b""
            raise
        return self.rbuf.raw[:n]

    def write(self, data):
        if not self.alive or self.info["ep_out"] is None or not data:
            return
        with self.wlock:
            for i in range(0, len(data), 512):
                part = data[i:i + 512]
                ctypes.memmove(self.wbuf, part, len(part))
                x = BulkTransfer(self.info["ep_out"], len(part), 100, ctypes.cast(self.wbuf, ctypes.c_void_p))
                try:
                    fcntl.ioctl(self.fd, USBDEVFS_BULK, x)
                except OSError as e:
                    log("write to", self.name, "failed:", repr(e))
                    return

    def close(self):
        self.alive = False
        try: fcntl.ioctl(self.fd, USBDEVFS_RELEASEINTERFACE, ctypes.c_uint(self.info["ifnum"]))
        except Exception: pass
        try: os.close(self.fd)
        except Exception: pass

DRUMS = "DRUMS"
ROUTING_PATH = os.path.join(APP_DIR, "routing.json")
CHANMAP_PATH = os.path.join(APP_DIR, "channel_map.json")   # device name -> channel that becomes the drum channel

class Hub:
    def __init__(self, state, seq, sounds):
        self.state, self.seq, self.sounds = state, seq, sounds
        self.ports = {}
        self.lock = threading.Lock()
        self.activity = {}               # device name -> last time it sent something
        self.failed = {}                 # key -> last error logged (so it's logged once)
        self.rev = 0
        try:
            self.remaps = {k: int(v) for k, v in json.load(open(CHANMAP_PATH)).items() if 1 <= int(v) <= 16}
        except Exception:
            self.remaps = {}
        try:
            self.routes = {k: list(v) for k, v in json.load(open(ROUTING_PATH)).items()}
        except Exception:
            self.routes = {}

    def names(self):
        with self.lock:
            seen, out = set(), []
            for p in self.ports.values():
                if p.name not in seen:
                    seen.add(p.name); out.append((p.name, p.is_controller))
            return out

    def default_route(self, name):
        """Before you change anything: controller -> everything, others -> controller."""
        names = [n for n, _ in self.names()]
        is_ctrl = CONFIG["controller_match"].lower() in name.lower()
        ctrls = [n for n in names if CONFIG["controller_match"].lower() in n.lower()]
        if is_ctrl:
            return [n for n in names if n != name] + [DRUMS]
        return ctrls + ([DRUMS] if not ctrls else [])

    def route_for(self, name):
        return self.routes[name] if name in self.routes else self.default_route(name)

    def set_route(self, src, dst, on):
        cur = list(self.route_for(src))
        if on and dst not in cur: cur.append(dst)
        if not on and dst in cur: cur.remove(dst)
        self.routes[src] = cur
        self.rev += 1
        tmp = ROUTING_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.routes, f, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, ROUTING_PATH)
        log("routing:", self.routes)

    def drum_channel(self):
        ch = CONFIG["channel_index"]
        return 9 if ch is None else ch

    def set_remap(self, name, ch):
        """ch 1-16: that channel from this device is treated as the drum channel. None = off."""
        if ch: self.remaps[name] = int(ch)
        else: self.remaps.pop(name, None)
        tmp = CHANMAP_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.remaps, f, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, CHANMAP_PATH)
        self.rev += 1
        log("channel map:", self.remaps)

    def targets(self, src):
        want = set(self.route_for(src.name))
        with self.lock:
            return [p for p in self.ports.values() if p is not src and p.alive and p.name in want]

    def manager_thread(self):
        while not self.state.quit:
            for info in scan_midi_devices():
                with self.lock:
                    known = info["key"] in self.ports
                if known or (info["ep_in"] is None and not info["rawmidi"]):
                    continue
                try:
                    port = open_port(info)
                except Exception as e:
                    if self.failed.get(info["key"]) != repr(e):
                        self.failed[info["key"]] = repr(e)
                        log("could not open", info["name"], repr(e))
                    continue
                with self.lock:
                    self.ports[info["key"]] = port
                log("connected:", info, "controller" if port.is_controller else "")
                threading.Thread(target=self.reader, args=(port,), daemon=True).start()
            time.sleep(1.0)

    def reader(self, port):
        want = CONFIG["channel_index"]
        try:
            while not self.state.quit:
                data = port.read()
                n = len(data)
                if not n:
                    continue
                self.activity[port.name] = time.time()
                route = self.route_for(port.name)
                to_drums = DRUMS in route
                remap = self.remaps.get(port.name)
                fwd_all, fwd_synth = bytearray(), bytearray()
                for i in range(0, n - 3, 4):
                    pkt = data[i:i + 4]
                    cin = pkt[0] & 0x0F
                    if cin == 0:
                        continue
                    st, d1, d2 = pkt[1], pkt[2], pkt[3]
                    if remap and 8 <= cin <= 14 and 0x80 <= st < 0xF0 and (st & 0x0F) == remap - 1:
                        st = (st & 0xF0) | self.drum_channel()          # e.g. keyboard channel 9 -> 10
                        pkt = bytes([pkt[0], st, d1, d2])
                    is_drum_note = cin in (8, 9) and want is not None and (st & 0x0F) == want
                    fwd_all += pkt
                    if not (is_drum_note and not CONFIG["fwd_drums"]):
                        fwd_synth += pkt                   # synths don't get the drum channel's notes
                    if not to_drums:
                        continue
                    if st == 0xF8: self.seq.on_clock(); continue
                    if st == 0xFA: self.seq.on_start(); continue
                    if st == 0xFB: self.seq.on_continue(); continue
                    if st == 0xFC: self.seq.on_stop(); continue
                    if cin == 0xB and d1 == 7 and (want is None or (st & 0x0F) == want):
                        self.sounds.set_cc_volume(d2)          # drum volume from the T5's DRUMS track
                        continue
                    if cin == 9 and d2 > 0 and (want is None or (st & 0x0F) == want):
                        if self.sounds.play(d1, d2):
                            self.state.flash[d1] = (time.time(), d2)
                if fwd_all:
                    for t in self.targets(port):
                        # the controller (T5) gets everything, so it can record drums too
                        out = fwd_all if t.is_controller else fwd_synth
                        if out:
                            t.write(bytes(out))
        except OSError as e:
            log("lost", port.name, repr(e))
        finally:
            if DRUMS in self.route_for(port.name):
                self.seq.ext_running = False
            port.close()
            with self.lock:
                self.ports.pop(port.info["key"], None)

# ================================================================ drawing
FONT = {
 "A": [14,17,17,31,17,17,17], "B": [30,17,17,30,17,17,30], "C": [14,17,16,16,16,17,14],
 "D": [30,17,17,17,17,17,30], "E": [31,16,16,30,16,16,31], "F": [31,16,16,30,16,16,16],
 "G": [14,17,16,23,17,17,15], "H": [17,17,17,31,17,17,17], "I": [14,4,4,4,4,4,14],
 "J": [7,2,2,2,2,18,12], "K": [17,18,20,24,20,18,17], "L": [16,16,16,16,16,16,31],
 "M": [17,27,21,21,17,17,17], "N": [17,17,25,21,19,17,17], "O": [14,17,17,17,17,17,14],
 "P": [30,17,17,30,16,16,16], "Q": [14,17,17,17,21,18,13], "R": [30,17,17,30,20,18,17],
 "S": [15,16,16,14,1,1,30], "T": [31,4,4,4,4,4,4], "U": [17,17,17,17,17,17,14],
 "V": [17,17,17,17,17,10,4], "W": [17,17,17,21,21,21,10], "X": [17,17,10,4,10,17,17],
 "Y": [17,17,17,10,4,4,4], "Z": [31,1,2,4,8,16,31],
 "0": [14,17,19,21,25,17,14], "1": [4,12,4,4,4,4,14], "2": [14,17,1,2,4,8,31],
 "3": [31,2,4,2,1,17,14], "4": [2,6,10,18,31,2,2], "5": [31,16,30,1,1,17,14],
 "6": [6,8,16,30,17,17,14], "7": [31,1,2,4,8,8,8], "8": [14,17,17,14,17,17,14],
 "9": [14,17,17,15,1,2,12], ":": [0,12,12,0,12,12,0], ".": [0,0,0,0,0,12,12],
 "-": [0,0,0,31,0,0,0], "/": [0,1,2,4,8,16,0], ">": [8,4,2,1,2,4,8], "+": [0,4,4,31,4,4,0],
 "<": [2,4,8,16,8,4,2], "!": [4,4,4,4,4,0,4], " ": [0]*7,
}
_text_cache = {}

def draw_text(r, s, x, y, scale, color):
    key = (s, x, y, scale)
    if key not in _text_cache:
        rects = []
        for ci, ch in enumerate(s.upper()):
            for ry, bits in enumerate(FONT.get(ch, FONT[" "])):
                for rx in range(5):
                    if bits & (16 >> rx):
                        rects.append((x + (ci * 6 + rx) * scale, y + ry * scale, scale, scale))
        if len(_text_cache) > 500: _text_cache.clear()
        _text_cache[key] = ((Rect * max(1, len(rects)))(*rects), len(rects))
    arr, n = _text_cache[key]
    if n:
        SDL_SetRenderDrawColor(r, *color, 255)
        SDL_RenderFillRects(r, arr, n)

def draw_web_info(r, web, x, y):
    if not web:
        return
    if web.ip:
        draw_text(r, "WEB %s:%d  PIN %s" % (web.ip, web.port, web.pin), x, y, 1, (90, 190, 255))
    else:
        draw_text(r, "WEB: NO WI-FI", x, y, 1, (120, 120, 120))

def text_w(s, scale): return len(s) * 6 * scale - scale

def fill(r, x, y, w, h, col):
    SDL_SetRenderDrawColor(r, *col, 255)
    SDL_RenderFillRect(r, Rect(x, y, w, h))

# ================================================================ input
ACTIONS = ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "X", "Y", "L1", "R1", "L2", "R2", "SELECT", "START", "MENU"]
BUTTONS_PATH = os.path.join(APP_DIR, "buttons.json")

_axis_rest = {}

def event_inputs(ev):
    """Turn a raw SDL event into a list of (ident, pressed) pairs."""
    t = int.from_bytes(ev[0:4], "little")
    if t in (SDL_JOYBUTTONDOWN, SDL_JOYBUTTONUP):
        return [("b%d" % ev[12], t == SDL_JOYBUTTONDOWN)]
    if t == SDL_JOYHATMOTION:
        h, v = ev[12], ev[13]
        return [("h%d_%d" % (h, bit), bool(v & bit)) for bit in (1, 2, 4, 8)]
    if t == SDL_JOYAXISMOTION:
        a, val = ev[12], int.from_bytes(ev[16:18], "little", signed=True)
        if a not in _axis_rest:
            # analogue triggers often rest at -32768; sticks/d-pad axes rest at 0
            _axis_rest[a] = val if abs(val) > 30000 else 0
        dev = val - _axis_rest[a]
        out = []
        for sign, tag in ((1, "+"), (-1, "-")):
            if dev * sign > 16000: out.append(("a%d%s" % (a, tag), True))
            elif dev * sign < 8000: out.append(("a%d%s" % (a, tag), False))
        return out
    if t in (SDL_KEYDOWN, SDL_KEYUP):
        if ev[13]:   # key repeat
            return []
        return [("k%d" % int.from_bytes(ev[20:24], "little"), t == SDL_KEYDOWN)]
    return []

class Input:
    REPEAT_DELAY, REPEAT_RATE = 0.35, 0.07

    def __init__(self):
        self.map = {}          # ident -> action
        self.held = {}         # action -> (pressed_at, last_repeat)
        self.raw_down = set()
        try:
            self.map = json.load(open(BUTTONS_PATH))
        except Exception:
            pass

    def configured(self):
        return set(ACTIONS) <= set(self.map.values())

    def feed(self, ev):
        """Returns list of actions pressed now."""
        pressed = []
        for ident, down in event_inputs(ev):
            if down and ident in self.raw_down:
                continue
            (self.raw_down.add if down else self.raw_down.discard)(ident)
            act = self.map.get(ident)
            if not act:
                continue            # unmapped (e.g. volume keys): ignored
            if down:
                self.held[act] = [time.time(), time.time()]
                pressed.append(act)
            else:
                self.held.pop(act, None)
        return pressed

    def repeats(self):
        out, now = [], time.time()
        for act in ("UP", "DOWN", "LEFT", "RIGHT", "L2", "R2"):
            h = self.held.get(act)
            if h and now - h[0] > self.REPEAT_DELAY and now - h[1] > self.REPEAT_RATE:
                h[1] = now
                out.append(act)
        return out

    def is_held(self, act): return act in self.held

def run_button_setup(ren, inp, state):
    """Ask for each button in turn; saves buttons.json."""
    mapping, idx = {}, 0
    ev = ctypes.create_string_buffer(64)
    last_input, armed_at = time.time(), time.time() + 0.6
    down = set()
    while idx < len(ACTIONS) and not state.quit:
        while SDL_PollEvent(ev):
            raw = ev.raw
            t = int.from_bytes(raw[0:4], "little")
            if t == SDL_QUIT or (t == SDL_KEYDOWN and int.from_bytes(raw[20:24], "little") == SDLK_ESCAPE):
                state.quit = True
            for ident, pressed in event_inputs(raw):
                if not pressed:
                    down.discard(ident); continue
                if ident in down or time.time() < armed_at:
                    continue
                down.add(ident)
                last_input = time.time()
                if ident in mapping:
                    continue        # already used for another action
                mapping[ident] = ACTIONS[idx]
                idx += 1
                armed_at = time.time() + 0.35
                break
        if time.time() - last_input > 90:
            log("button setup timed out"); state.quit = True
        if ren:
            fill(ren, 0, 0, 640, 480, (14, 14, 18))
            draw_text(ren, "BUTTON SETUP", 140, 60, 5, (255, 90, 40))
            if idx < len(ACTIONS):
                draw_text(ren, "PRESS", 250, 170, 4, (200, 200, 200))
                name = ACTIONS[idx]
                draw_text(ren, name, (640 - text_w(name, 7)) // 2, 230, 7, (255, 255, 255))
                draw_text(ren, "%d OF %d" % (idx + 1, len(ACTIONS)), 268, 320, 3, (140, 140, 140))
            draw_text(ren, "D-PAD, FACE BUTTONS, SHOULDERS, SELECT, START, MENU", 20, 400, 2, (120, 120, 120))
            draw_text(ren, "VOLUME BUTTONS WILL BE IGNORED", 140, 430, 2, (120, 120, 120))
            SDL_RenderPresent(ren)
        SDL_Delay(16)
    if idx == len(ACTIONS):
        with open(BUTTONS_PATH, "w") as f:
            json.dump(mapping, f, indent=1)
            f.flush(); os.fsync(f.fileno())
        inp.map = mapping
        log("buttons saved:", mapping)

# ================================================================ app
class State:
    def __init__(self):
        self.flash, self.quit = {}, False
        self.message, self.message_at = "", 0.0
        self.reload_kit = None

    def say(self, msg):
        self.message, self.message_at = msg, time.time()

class Editor:
    def __init__(self, seq, sounds, state):
        self.seq, self.sounds, self.state = seq, sounds, state
        self.row, self.col = 0, 0
        self.clipboard = None

    def handle(self, act, inp):
        seq, st = self.seq, self.state
        sel = inp.is_held("SELECT")
        pat = seq.patterns[seq.current]
        if act == "MENU" or (sel and act == "START"):
            st.quit = True
        elif sel and act == "X":
            for r in pat: r[:] = [0] * STEPS
            seq.touched(); st.say("PATTERN %02d CLEARED" % (seq.current + 1))
        elif sel and act == "Y":
            if self.clipboard:
                seq.patterns[seq.current] = [list(r) for r in self.clipboard]
                seq.touched(); st.say("PASTED INTO %02d" % (seq.current + 1))
            else:
                st.say("NOTHING COPIED YET")
        elif act == "Y":
            self.clipboard = [list(r) for r in pat]
            st.say("PATTERN %02d COPIED" % (seq.current + 1))
        elif act == "UP": self.row = (self.row - 1) % len(ROWS)
        elif act == "DOWN": self.row = (self.row + 1) % len(ROWS)
        elif act == "LEFT": self.col = (self.col - 1) % STEPS
        elif act == "RIGHT": self.col = (self.col + 1) % STEPS
        elif act == "A":
            pat[self.row][self.col] = 0 if pat[self.row][self.col] else 1
            seq.touched()
            if pat[self.row][self.col] and not seq.running():
                self.sounds.play(ROWS[self.row][1], VEL_NORMAL)
        elif act == "X":
            v = pat[self.row][self.col]
            pat[self.row][self.col] = 1 if v == 2 else 2
            seq.touched()
        elif act == "B":
            note = ROWS[self.row][1]
            if self.sounds.play(note, VEL_NORMAL):
                st.flash[note] = (time.time(), VEL_NORMAL)
        elif sel and act == "R1":
            if not seq.song:
                st.say("NO SONG CHAIN YET - MAKE ONE ON THE WEB PAGE")
            else:
                seq.song_mode = not seq.song_mode
                seq.song_fresh = True
                seq.touched(); st.say("SONG MODE ON" if seq.song_mode else "PATTERN MODE")
        elif act in ("L1", "R1") and seq.song_mode:
            st.say("SONG MODE - SELECT+R1 FOR PATTERN MODE")
        elif act in ("L1", "R1"):
            base = seq.queued if seq.queued is not None else seq.current
            nxt = (base + (1 if act == "R1" else -1)) % NUM_PATTERNS
            if seq.running():
                seq.queued = nxt
                st.say("PATTERN %02d NEXT BAR" % (nxt + 1))
            else:
                seq.current, seq.queued = nxt, None
            seq.touched()
        elif act in ("L2", "R2"):
            if seq.external():
                st.say("TEMPO FOLLOWS THE T5")
            else:
                step = 10 if sel else 1
                seq.bpm = max(40, min(300, seq.bpm + (step if act == "R2" else -step)))
                seq.touched()
        elif act == "START":
            if not seq.toggle_internal():
                st.say("THE T5 CONTROLS PLAY/STOP")

    def draw(self, r, hub):
        seq, st = self.seq, self.state
        fill(r, 0, 0, 640, 480, (14, 14, 18))
        # header
        draw_text(r, "DRUM", 8, 8, 3, (255, 90, 40))
        ptxt = "PAT %02d" % (seq.current + 1)
        if seq.song_mode and seq.song:
            ptxt = "SNG %d/%d" % (seq.song_pos % len(seq.song) + 1, len(seq.song))
        elif seq.queued is not None: ptxt += ">%02d" % (seq.queued + 1)
        draw_text(r, ptxt, 150, 8, 3, (230, 230, 230))
        bpm = seq.display_bpm()
        draw_text(r, "BPM %d" % round(bpm) if bpm else "BPM --", 330, 8, 3, (230, 230, 230))
        draw_text(r, "EXT" if seq.external() else "INT", 468, 8, 3,
                  (80, 200, 255) if seq.external() else (140, 140, 140))
        run = seq.running()
        draw_text(r, "PLAY" if run else "STOP", 560, 8, 3, (80, 230, 120) if run else (140, 140, 140))
        # hub line
        names = hub.names()
        if names:
            hub_txt = "  ".join(("*" if c else "") + n.upper()[:16] for n, c in names)
            hub_txt = hub_txt.replace("*", "> ")
        else:
            hub_txt = "NO USB MIDI DEVICES"
        draw_text(r, hub_txt[:26], 8, 36, 2, (120, 200, 140) if names else (255, 190, 60))
        draw_web_info(r, getattr(self, "web", None), 330, 40)

        # grid
        top, rh, lx, cx, cw = 58, 30, 8, 104, 33
        now = time.time()
        lit = {}
        for note, (t, vel) in list(st.flash.items()):
            age = now - t
            if age < 0.2:
                row = NOTE_TO_ROW.get(note)
                if row is not None: lit[row] = max(lit.get(row, 0), 1 - age / 0.2)
            else:
                st.flash.pop(note, None)
        pat = seq.patterns[seq.current]
        play_col = seq.step if run else -1
        for ri, (label, _) in enumerate(ROWS):
            y = top + ri * rh
            col = ROW_COLOURS[ri]
            k = lit.get(ri, 0)
            lc = [int(c * (0.55 + 0.45 * k)) for c in col]
            if ri == self.row:
                fill(r, 0, y, 100, rh - 2, (40, 40, 52))
            draw_text(r, label, lx, y + 8, 2, lc)
            for s in range(STEPS):
                x = cx + s * cw
                v = pat[ri][s]
                beat_bg = (34, 34, 42) if (s // 4) % 2 == 0 else (26, 26, 32)
                if s == play_col: beat_bg = (70, 70, 84)
                c = beat_bg
                if v == 1: c = [int(q * 0.6) for q in col]
                if v == 2: c = col
                if v and s == play_col: c = [min(255, q + 60) for q in c]
                fill(r, x + 2, y + 2, cw - 4, rh - 4, c)
                if v == 2:
                    fill(r, x + cw // 2 - 3, y + rh // 2 - 3, 6, 6, (255, 255, 255))
        # cursor
        cx0, cy0 = cx + self.col * cw, top + self.row * rh
        for (x, y, w, h) in ((cx0, cy0, cw, 2), (cx0, cy0 + rh - 2, cw, 2), (cx0, cy0, 2, rh), (cx0 + cw - 2, cy0, 2, rh)):
            fill(r, x, y, w, h, (255, 255, 255))
        # footer
        if now - st.message_at < 2.0:
            draw_text(r, st.message, 8, 424, 2, (255, 220, 80))
        draw_text(r, "A STEP  X ACCENT  B HEAR  L1/R1 PATTERN  L2/R2 BPM  START PLAY  SEL+A ROUTING  SEL+B SONG", 8, 448, 1, (130, 130, 130))
        draw_text(r, "Y COPY  SEL+Y PASTE  SEL+X CLEAR  SEL+R1 SONG MODE  SEL+L1 MIXER  MENU/HOLD START: EXIT", 8, 462, 1, (130, 130, 130))
        SDL_RenderPresent(r)

class RoutingPage:
    """Rows send to columns. DRUMS = play channel-10 notes and follow that device's clock."""
    def __init__(self, hub, state):
        self.hub, self.state = hub, state
        self.r, self.c = 0, 0
        self.active = False

    def lists(self):
        srcs = [n for n, _ in self.hub.names()]
        return srcs, srcs + [DRUMS]

    def handle(self, act, inp):
        srcs, dsts = self.lists()
        if act == "MENU":
            self.state.quit = True
        elif act == "B" or (act == "A" and inp.is_held("SELECT")):
            self.active = False
        elif not srcs:
            return
        elif act == "UP": self.r = (self.r - 1) % len(srcs)
        elif act == "DOWN": self.r = (self.r + 1) % len(srcs)
        elif act == "LEFT": self.c = (self.c - 1) % len(dsts)
        elif act == "RIGHT": self.c = (self.c + 1) % len(dsts)
        elif act == "X":
            self.r = min(self.r, len(srcs) - 1)
            src = srcs[self.r]
            drum = self.hub.drum_channel() + 1
            cur = self.hub.remaps.get(src)
            nxt = (cur or 0) + 1
            if nxt == drum: nxt += 1
            if nxt > 16: nxt = None
            self.hub.set_remap(src, nxt)
            self.state.say(("%s: CHANNEL %d PLAYS AS %d (DRUMS)" % (src.upper()[:14], nxt, drum)) if nxt
                           else "%s: NO CHANNEL CHANGE" % src.upper()[:14])
        elif act == "A":
            self.r, self.c = min(self.r, len(srcs) - 1), min(self.c, len(dsts) - 1)
            src, dst = srcs[self.r], dsts[self.c]
            if src == dst:
                self.state.say("A DEVICE CANNOT SEND TO ITSELF")
                return
            on = dst not in self.hub.route_for(src)
            self.hub.set_route(src, dst, on)
            self.state.say(("%s > %s ON" if on else "%s > %s OFF") % (src.upper()[:14], dst.upper()[:14]))

    def draw(self, r):
        st = self.state
        fill(r, 0, 0, 640, 480, (14, 14, 18))
        draw_text(r, "ROUTING", 8, 8, 3, (255, 90, 40))
        draw_text(r, "EACH ROW SENDS TO THE TICKED COLUMNS", 150, 14, 2, (170, 170, 170))
        srcs, dsts = self.lists()
        if not srcs:
            draw_text(r, "NO USB MIDI DEVICES CONNECTED", 60, 200, 3, (255, 190, 60))
        else:
            self.r, self.c = min(self.r, len(srcs) - 1), min(self.c, len(dsts) - 1)
            x0, top, rh = 208, 110, 44
            cw = min(104, (632 - x0) // len(dsts))
            chars = max(3, cw // 6 - 1)
            draw_text(r, "FROM", 8, top - 26, 2, (120, 120, 120))
            for ci, name in enumerate(dsts):
                n = name.upper()
                col = (255, 90, 40) if name == DRUMS else (200, 200, 200)
                draw_text(r, n[:chars], x0 + ci * cw + 4, 62, 1, col)
                draw_text(r, n[chars:2 * chars], x0 + ci * cw + 4, 74, 1, col)
            now = time.time()
            for ri, src in enumerate(srcs):
                y = top + ri * rh
                if ri == self.r:
                    fill(r, 0, y - 4, 200, rh - 4, (40, 40, 52))
                busy = now - self.hub.activity.get(src, 0) < 0.3
                fill(r, 8, y + 8, 8, 8, (80, 230, 120) if busy else (50, 50, 60))
                draw_text(r, src.upper()[:15], 22, y + 2, 2, (230, 230, 230))
                rm = self.hub.remaps.get(src)
                if rm:
                    draw_text(r, "CH %d > %d DRUMS" % (rm, self.hub.drum_channel() + 1), 22, y + 21, 1, (255, 90, 40))
                route = self.hub.route_for(src)
                for ci, dst in enumerate(dsts):
                    x = x0 + ci * cw
                    bx, by, bs = x + (cw - 28) // 2, y, 28
                    if dst == src:
                        fill(r, bx, by + 12, bs, 4, (50, 50, 60))
                        continue
                    on = dst in route
                    fill(r, bx, by, bs, bs, (90, 90, 104))
                    fill(r, bx + 2, by + 2, bs - 4, bs - 4, (80, 220, 120) if on else (24, 24, 30))
            cx = x0 + self.c * cw + (cw - 28) // 2 - 4
            cy = top + self.r * rh - 4
            for (x, y, w, h) in ((cx, cy, 36, 2), (cx, cy + 34, 36, 2), (cx, cy, 2, 36), (cx + 34, cy, 2, 36)):
                fill(r, x, y, w, h, (255, 255, 255))
        if time.time() - st.message_at < 2.0:
            draw_text(r, st.message, 8, 400, 2, (255, 220, 80))
        draw_text(r, "DRUMS: PLAYS CHANNEL 10 NOTES AND FOLLOWS ITS CLOCK", 8, 430, 1, (130, 130, 130))
        draw_text(r, "GREEN DOT: DEVICE IS SENDING. SAVED BY DEVICE NAME", 8, 444, 1, (130, 130, 130))
        draw_web_info(r, getattr(self, "web", None), 330, 444)
        draw_text(r, "A TICK/UNTICK   X CHANNEL TO PLAY AS DRUMS   B BACK TO PATTERNS   MENU EXIT", 8, 462, 1, (130, 130, 130))
        SDL_RenderPresent(r)

class MixerPage:
    """Sound output, master level and a level for each drum (0-127, 100 = normal).
    Levels are saved with the song; the output choice is saved in audio.json."""
    STEP = 5

    def __init__(self, seq, sounds, state, audio):
        self.seq, self.sounds, self.state, self.audio = seq, sounds, state, audio
        self.sel = 1                        # 0 = OUTPUT, 1 = MASTER, 2-13 = drums
        self.active = False

    def _get(self, i):
        return self.seq.master_vol if i == 1 else self.seq.row_vols[i - 2]

    def _set(self, i, v):
        v = max(0, min(127, v))
        if i == 1: self.seq.master_vol = v
        else: self.seq.row_vols[i - 2] = v
        self.seq.touched()

    def _cycle_output(self, d):
        ch = self.audio.choices()
        i = ch.index(self.audio.wanted) if self.audio.wanted in ch else 0
        self.audio.choose(ch[(i + d) % len(ch)])

    def handle(self, act, inp):
        n = len(ROWS) + 2
        if act == "MENU":
            self.state.quit = True
        elif act == "B" or (act == "L1" and inp.is_held("SELECT")):
            self.active = False
        elif act == "UP": self.sel = (self.sel - 1) % n
        elif act == "DOWN": self.sel = (self.sel + 1) % n
        elif act in ("LEFT", "RIGHT") and self.sel == 0:
            self._cycle_output(1 if act == "RIGHT" else -1)
        elif act in ("LEFT", "RIGHT"):
            step = self.STEP * (3 if inp.is_held("SELECT") else 1)
            self._set(self.sel, self._get(self.sel) + (step if act == "RIGHT" else -step))
        elif act == "X" and self.sel == 0:
            self.audio.choose("")
        elif act == "X":
            self._set(self.sel, 100)
            self.state.say("RESET TO 100")
        elif act == "A":
            notes = [ROWS[self.sel - 2][1]] if self.sel >= 2 else [36, 38, 42]
            for note in notes:
                if self.sounds.play(note, VEL_NORMAL):
                    self.state.flash[note] = (time.time(), VEL_NORMAL)
        elif act == "START":
            if not self.seq.toggle_internal():
                self.state.say("THE T5 CONTROLS PLAY/STOP")

    def draw(self, r):
        st = self.state
        fill(r, 0, 0, 640, 480, (14, 14, 18))
        draw_text(r, "MIXER", 8, 8, 3, (255, 90, 40))
        draw_text(r, "100 IS NORMAL - SAVED WITH THE SONG", 120, 14, 2, (150, 150, 150))
        y0, rh, bx, bw = 44, 26, 150, 380
        now = time.time()
        for i in range(len(ROWS) + 2):
            y = y0 + i * rh
            if i == self.sel:
                fill(r, 4, y - 2, 632, rh - 2, (44, 44, 58))
            if i == 0:
                a = self.audio
                name = a.label(a.wanted)
                if a.wanted and a.current != a.wanted:
                    name += " (NOT FOUND)"
                draw_text(r, "OUTPUT", 22, y + 5, 2, (230, 230, 230))
                draw_text(r, "< " + name.upper()[:36] + " >", bx, y + 5, 2,
                          (90, 190, 255) if i == self.sel else (200, 200, 200))
                continue
            if i == 1:
                label, col = "MASTER", (255, 255, 255)
            else:
                label, col = ROWS[i - 2][0], ROW_COLOURS[i - 2]
                t = st.flash.get(ROWS[i - 2][1])
                if t and now - t[0] < 0.15:
                    fill(r, 8, y + 6, 8, 12, col)
            v = self._get(i)
            draw_text(r, label, 22, y + 5, 2, col if i > 1 else (230, 230, 230))
            fill(r, bx, y + 5, bw, 14, (34, 34, 42))
            fill(r, bx, y + 5, int(bw * v / 127), 14, [int(c * 0.75) for c in col])
            fill(r, bx + int(bw * 100 / 127), y + 2, 2, 20, (200, 200, 200))     # the 100 mark
            draw_text(r, "%3d" % v, bx + bw + 16, y + 5, 2, (230, 230, 230))
            if i == 1 and abs(self.sounds.gain - 1.0) > 0.001:
                draw_text(r, "T5 VOL", 590, y + 9, 1, (90, 190, 255))
        if time.time() - st.message_at < 2.0:
            draw_text(r, st.message, 8, 430, 2, (255, 220, 80))
        draw_text(r, "UP/DOWN CHOOSE  LEFT/RIGHT LEVEL OR OUTPUT - HOLD SELECT FOR BIGGER STEPS  X RESET", 8, 444, 1, (130, 130, 130))
        draw_text(r, "A HEAR  START PLAY  B BACK   THE T5 DRUMS TRACK VOLUME ALSO APPLIES", 8, 460, 1, (130, 130, 130))
        SDL_RenderPresent(r)

class SongPage:
    """Build the song chain on the device."""
    VISIBLE = 9

    def __init__(self, seq, state, editor):
        self.seq, self.state, self.editor = seq, state, editor
        self.sel, self.top = 0, 0
        self.active = False

    def handle(self, act, inp):
        seq, st = self.seq, self.state
        sel = inp.is_held("SELECT")
        chain = seq.song
        n = len(chain)                           # row n is "+ ADD PATTERN"
        self.sel = min(self.sel, n)
        cur = chain[self.sel] if self.sel < n else None
        changed = False
        if act == "MENU":
            st.quit = True
        elif act == "B" or (sel and act == "B"):
            self.active = False
        elif sel and act == "R1":
            if not chain:
                st.say("ADD A PATTERN FIRST")
            else:
                seq.song_mode, seq.song_fresh = not seq.song_mode, True
                seq.touched(); st.say("SONG MODE ON" if seq.song_mode else "PATTERN MODE")
        elif sel and act in ("UP", "DOWN") and cur:
            j = self.sel + (-1 if act == "UP" else 1)
            if 0 <= j < n:
                chain[self.sel], chain[j] = chain[j], chain[self.sel]
                self.sel = j; changed = True
        elif act == "UP": self.sel = (self.sel - 1) % (n + 1)
        elif act == "DOWN": self.sel = (self.sel + 1) % (n + 1)
        elif act in ("LEFT", "RIGHT") and cur:
            cur[0] = (cur[0] + (1 if act == "RIGHT" else -1)) % NUM_PATTERNS; changed = True
        elif act in ("L1", "R1") and cur:
            cur[1] = max(1, min(64, cur[1] + (1 if act == "R1" else -1))); changed = True
        elif act == "A":
            if len(chain) >= 64:
                st.say("THE CHAIN IS FULL (64)")
            elif cur:
                chain.insert(self.sel + 1, list(cur)); self.sel += 1; changed = True
            else:
                chain.append([seq.current, 1]); self.sel = len(chain) - 1; changed = True
        elif act == "X" and cur:
            chain.pop(self.sel)
            if not chain: seq.song_mode = False
            changed = True
        elif act == "Y" and cur:
            if seq.song_mode and seq.running():
                st.say("STOP OR LEAVE SONG MODE TO EDIT")
            else:
                seq.current, seq.queued = cur[0], None
                self.active = False
                st.say("EDITING PATTERN %02d" % (cur[0] + 1))
        elif act == "START":
            if not seq.toggle_internal():
                st.say("THE T5 CONTROLS PLAY/STOP")
        elif act in ("L2", "R2"):
            if seq.external():
                st.say("TEMPO FOLLOWS THE T5")
            else:
                seq.bpm = max(40, min(300, seq.bpm + ((10 if sel else 1) * (1 if act == "R2" else -1))))
                seq.touched()
        if changed:
            seq.song_fresh = True
            seq.touched()

    def draw(self, r):
        seq, st = self.seq, self.state
        fill(r, 0, 0, 640, 480, (14, 14, 18))
        draw_text(r, "SONG", 8, 8, 3, (255, 90, 40))
        draw_text(r, seq.name[:16], 90, 14, 2, (200, 200, 200))
        mode_on = seq.song_mode and bool(seq.song)
        draw_text(r, "SONG MODE ON" if mode_on else "SONG MODE OFF", 400, 14, 2,
                  (80, 230, 120) if mode_on else (140, 140, 140))
        chain = seq.song
        n = len(chain)
        bars = sum(c[1] for c in chain)
        bpm = seq.display_bpm()
        draw_text(r, "%d BARS  BPM %s  %s" % (bars, round(bpm) if bpm else "--", "PLAY" if seq.running() else "STOP"),
                  8, 40, 2, (150, 150, 150))
        self.sel = min(self.sel, n)
        if self.sel < self.top: self.top = self.sel
        if self.sel >= self.top + self.VISIBLE: self.top = self.sel - self.VISIBLE + 1
        y0, rh = 70, 36
        playing = seq.song_pos % n if (n and mode_on and seq.running()) else -1
        for i in range(self.top, min(n + 1, self.top + self.VISIBLE)):
            y = y0 + (i - self.top) * rh
            if i == self.sel:
                fill(r, 4, y - 3, 632, rh - 4, (44, 44, 58))
            if i == n:
                draw_text(r, "+ ADD PATTERN", 60, y + 6, 2, (120, 200, 255))
                continue
            p, reps = chain[i]
            if i == playing:
                fill(r, 4, y - 3, 6, rh - 4, (80, 230, 120))
            draw_text(r, "%2d" % (i + 1), 16, y + 6, 2, (120, 120, 120))
            draw_text(r, "PATTERN %02d" % (p + 1), 60, y + 6, 2, (230, 230, 230))
            draw_text(r, "X %d" % reps, 220, y + 6, 2, (255, 200, 90))
            # tiny preview of the pattern: one column per step, lit if anything plays there
            pat = seq.patterns[p]
            for s_ in range(STEPS):
                hits = [ri for ri in range(len(ROWS)) if pat[ri][s_]]
                col = ROW_COLOURS[hits[0]] if hits else (40, 40, 50)
                fill(r, 300 + s_ * 20, y + 4, 16, 18, col if hits else (34, 34, 42))
        if n > self.VISIBLE:
            draw_text(r, "%d-%d OF %d" % (self.top + 1, min(n, self.top + self.VISIBLE), n), 540, 40, 1, (120, 120, 120))
        if time.time() - st.message_at < 2.0:
            draw_text(r, st.message, 8, 400, 2, (255, 220, 80))
        draw_text(r, "UP/DOWN SELECT  LEFT/RIGHT PATTERN  L1/R1 REPEATS  A ADD/DUPLICATE  X DELETE", 8, 430, 1, (130, 130, 130))
        draw_text(r, "SEL+UP/DOWN MOVE  Y EDIT PATTERN  SEL+R1 SONG MODE  START PLAY  B BACK", 8, 446, 1, (130, 130, 130))
        draw_text(r, "SAVE SONGS BY NAME ON THE WEB PAGE - THE CHAIN ITSELF SAVES AUTOMATICALLY", 8, 462, 1, (100, 100, 100))
        SDL_RenderPresent(r)

def main():
    load_config()
    if SDL_Init(SDL_INIT_VIDEO | SDL_INIT_JOYSTICK) != 0:
        log("SDL_Init failed:", SDL_GetError()); return 1
    if not init_audio_subsystem():
        return 1
    state = State()
    sounds = Sounds()
    audio = AudioOut(sounds, state)
    audio.check(force=True)
    if audio.current is None:
        log("no audio output could be opened"); return 1

    win = SDL_CreateWindow(b"Drum", 0, 0, 640, 480, 0x1 | 0x4)
    ren = (SDL_CreateRenderer(win, -1, 0x2 | 0x4) or SDL_CreateRenderer(win, -1, 0x1)) if win else None
    if ren:
        SDL_RenderSetLogicalSize(ren, 640, 480); SDL_ShowCursor(0)
    else:
        log("no display:", SDL_GetError())
    for i in range(SDL_NumJoysticks()):
        SDL_JoystickOpen(i)

    seq = Sequencer(sounds, state)
    sounds.mixer = seq
    hub = Hub(state, seq, sounds)
    inp = Input()
    if not inp.configured():
        run_button_setup(ren, inp, state)

    threading.Thread(target=hub.manager_thread, daemon=True).start()
    threading.Thread(target=seq.internal_thread, daemon=True).start()
    editor = Editor(seq, sounds, state)
    routing = RoutingPage(hub, state)
    songpage = SongPage(seq, state, editor)
    mixer = MixerPage(seq, sounds, state, audio)
    web = None
    try:
        from web import WebApp
        web = WebApp(APP_DIR, CONFIG, seq, hub, sounds, state, editor, ROWS, log)
        web.audio = audio
        web.start()
    except Exception:
        log("web interface failed to start:", traceback.format_exc())
    editor.web = routing.web = web

    ev = ctypes.create_string_buffer(64)
    while not state.quit:
        while SDL_PollEvent(ev):
            raw = ev.raw
            t = int.from_bytes(raw[0:4], "little")
            if t == SDL_QUIT:
                state.quit = True
            elif t == SDL_JOYDEVICEADDED:
                SDL_JoystickOpen(int.from_bytes(raw[8:12], "little", signed=True))
            elif t in (SDL_AUDIODEVICEADDED, SDL_AUDIODEVICEREMOVED) and not raw[12]:
                audio.next_check = 0.0          # an output came or went: look now
            for act in inp.feed(raw):
                if not (routing.active or songpage.active or mixer.active) and inp.is_held("SELECT") \
                        and act in ("A", "B", "L1"):
                    {"A": routing, "B": songpage, "L1": mixer}[act].active = True
                    continue
                page = routing if routing.active else songpage if songpage.active else mixer if mixer.active else editor
                page.handle(act, inp)
        for act in inp.repeats():
            page = routing if routing.active else songpage if songpage.active else mixer if mixer.active else editor
            page.handle(act, inp)
        h = inp.held.get("START")
        if h and time.time() - h[0] > 2.0:
            state.quit = True
        if seq.dirty_at and time.time() - seq.dirty_at > 2.0:
            seq.save()
        audio.check()
        if state.reload_kit:
            kit, state.reload_kit = state.reload_kit, None
            CONFIG["kit"] = kit
            sounds.load_kit(kit)
            state.say("KIT %s LOADED" % kit.upper()[:20])
        if ren:
            if routing.active: routing.draw(ren)
            elif songpage.active: songpage.draw(ren)
            elif mixer.active: mixer.draw(ren)
            else: editor.draw(ren, hub)
        SDL_Delay(16)

    log("exiting")
    seq.save()
    try: os.sync()
    except Exception: pass
    time.sleep(0.2)
    Mix_CloseAudio()
    SDL_Quit()
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log(traceback.format_exc())
        raise
