"""
Song exporters for Drum808.

* to_t5s(): a song file the T5 Sequencer loads from its SD card (/songs/NAME.t5s).
  Byte layout matches songRead()/songWrite() in the T5's storage.cpp, file version 7:
    FileHeader  "T5SQ", version, tracks=8, clips=8, nameLen=8, bpm (uint16)
    8 x TrackRecord (75 bytes) each followed by 8 x (ClipRecord length,count + count x Note)
    Note = start (uint16, ticks, 6 per step), pitch, velocity, length (uint16)
* to_midi(): the arranged song as a Standard MIDI File (type 1), drums on channel 10.
"""
import struct

T5_TRACKS, T5_CLIPS, T5_NAME_LEN, T5_KIT = 8, 8, 8, 8
T5_MAX_NOTES, TICKS_PER_STEP, STEPS = 64, 6, 16
T5_DEFAULT_KIT = [36, 38, 39, 42, 46, 45, 49, 51]
VEL = {1: 100, 2: 127}

# The T5's own defaults (seqLoadDefaults): track 1 drums ch10, 2-5 FM-1 parts ch1-4, 6-8 spare
T5_NAMES = ["DRUMS", "PART 1", "PART 2", "PART 3", "PART 4", "TRACK 6", "TRACK 7", "TRACK 8"]
T5_CHANNELS = [10, 1, 2, 3, 4, 5, 6, 7]


def song_patterns(song):
    """Patterns to export, in song order: the chain's distinct patterns, else every non-empty one."""
    order = []
    for p, _ in song.get("song", []):
        if p not in order:
            order.append(p)
    if not order:
        order = [i for i, pat in enumerate(song["patterns"]) if any(any(r) for r in pat)]
    return order


def _track_record(name, drum, channel, velocity, kit, note=48):
    nm = name.encode("ascii", "replace")[:T5_NAME_LEN - 1].ljust(T5_NAME_LEN, b"\0")
    kit = (list(kit) + T5_DEFAULT_KIT)[:T5_KIT]
    return struct.pack("<6B8sB8B40sB11s",
                       0,                      # muted
                       0 if drum else 1,       # type: 0 drum, 1 melodic
                       note, channel, velocity,
                       0,                      # activeClip
                       nm, 0,                  # name, inChannel (0 = any)
                       *kit,
                       b"", 0, b"")            # no FM-1 sound remembered


def to_t5s(song, rows):
    """song: Drum808 song dict; rows: [(label, note), ...]. Returns (bytes, notes list)."""
    notes_out = []
    order = song_patterns(song)
    if len(order) > T5_CLIPS:
        notes_out.append("The T5 has 8 clips per track; patterns after the 8th (%s) were left out."
                         % ", ".join(str(p + 1) for p in order[T5_CLIPS:]))
        order = order[:T5_CLIPS]

    # Which drums are used, in the RG35XX's row order
    used = [r for r in range(len(rows))
            if any(song["patterns"][p][r][s] for p in order for s in range(STEPS))]
    first, second = used[:T5_KIT], used[T5_KIT:]
    if second:
        notes_out.append("More than 8 drums are used, so %s went on track 8 (DRUMS 2)."
                         % ", ".join(rows[r][0] for r in second))

    def kit_for(row_ids):
        kit = [rows[r][1] for r in row_ids]
        for n in T5_DEFAULT_KIT:                 # fill spare slots with the T5's usual sounds
            if len(kit) >= T5_KIT: break
            if n not in kit: kit.append(n)
        return kit

    def clips_for(row_ids, label):
        out = []
        for c in range(T5_CLIPS):
            hits = []
            if c < len(order):
                pat = song["patterns"][order[c]]
                for s in range(STEPS):            # in start order, as the T5 keeps them
                    for r in row_ids:
                        v = pat[r][s]
                        if v:
                            hits.append((s * TICKS_PER_STEP, rows[r][1], VEL.get(v, 100), TICKS_PER_STEP // 2))
                if len(hits) > T5_MAX_NOTES:
                    notes_out.append("Clip %d on %s had %d hits; the T5 holds 64, so the last %d were dropped."
                                     % (c + 1, label, len(hits), len(hits) - T5_MAX_NOTES))
                    hits = hits[:T5_MAX_NOTES]
            out.append(hits)
        return out

    tracks = []
    for t in range(T5_TRACKS):
        if t == 0:
            tracks.append((_track_record("DRUMS", True, 10, 110, kit_for(first)), clips_for(first, "DRUMS")))
        elif t == 7 and second:
            tracks.append((_track_record("DRUMS 2", True, 10, 110, kit_for(second)), clips_for(second, "DRUMS 2")))
        else:
            tracks.append((_track_record(T5_NAMES[t], False, T5_CHANNELS[t], 100, T5_DEFAULT_KIT),
                           [[] for _ in range(T5_CLIPS)]))

    bpm = int(round(max(40, min(300, float(song.get("bpm", 120))))))
    data = bytearray(struct.pack("<4sBBBBH", b"T5SQ", 7, T5_TRACKS, T5_CLIPS, T5_NAME_LEN, bpm))
    for rec, clips in tracks:
        data += rec
        for hits in clips:
            data += struct.pack("<BB", STEPS, len(hits))
            for start, pitch, vel, length in hits:
                data += struct.pack("<HBBH", start, pitch, vel, length)
    return bytes(data), notes_out


# ---------------------------------------------------------------- MIDI file
def _varlen(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    return bytes(reversed(out))


def _chunk(kind, body): return kind + struct.pack(">I", len(body)) + body


def to_midi(song, rows, ppq=96):
    """The song as arranged (chain with repeats, or every non-empty pattern once)."""
    chain = [(p, n) for p, n in song.get("song", [])] or [(p, 1) for p in song_patterns(song)]
    step_ticks = ppq // 4
    events = []                                  # (time, order, bytes)
    bar = 0
    for p, reps in chain:
        pat = song["patterns"][p]
        for _ in range(reps):
            for s in range(STEPS):
                for r, (_, note) in enumerate(rows):
                    v = pat[r][s]
                    if v:
                        t = (bar * STEPS + s) * step_ticks
                        events.append((t, 1, bytes([0x99, note, VEL.get(v, 100)])))
                        events.append((t + step_ticks // 2, 0, bytes([0x89, note, 0])))
            bar += 1
    events.sort(key=lambda e: (e[0], e[1]))
    end = bar * STEPS * step_ticks

    tempo = int(60000000 / max(40, min(300, float(song.get("bpm", 120)))))
    name = song.get("name", "DRUM808").encode("ascii", "replace")
    trk0 = (b"\x00\xff\x03" + _varlen(len(name)) + name +
            b"\x00\xff\x51\x03" + tempo.to_bytes(3, "big") +
            b"\x00\xff\x58\x04\x04\x02\x18\x08" + b"\x00\xff\x2f\x00")
    body, now = bytearray(b"\x00\xff\x03\x05DRUMS"), 0
    for t, _, msg in events:
        body += _varlen(t - now) + msg
        now = t
    body += _varlen(max(0, end - now)) + b"\xff\x2f\x00"
    return (_chunk(b"MThd", struct.pack(">HHH", 1, 2, ppq)) +
            _chunk(b"MTrk", trk0) + _chunk(b"MTrk", bytes(body)))
