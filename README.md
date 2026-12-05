# Drum808

An 808-style drum machine, pattern and song sequencer, and USB MIDI hub for the
**Anbernic RG35XX** (H700 models) running **muOS**. Made to work with the
T5 Sequencer and an M-VAVE FM-1.

- 12 drums × 16 steps, 16 patterns, accents, song chains with song mode
- Follows the T5's MIDI clock and start/stop, or runs on its own tempo
- USB MIDI hub: routes the T5, the FM-1 and other USB MIDI gear through a powered hub
  (reads USB MIDI directly through usbfs, because the muOS kernel has no USB MIDI driver)
- Web page over Wi-Fi (port 8080, PIN on the screen): patterns, songs, routing, kit uploads
- Exports songs as T5 `.t5s` files and MIDI files, and sends them to the T5 over Wi-Fi

The full user manual is in [docs](docs/T5%20and%20Drum808%20User%20Manual.pdf).

## Install

Copy this folder (without `.git`, `tools` and `docs`) to the muOS SD card as
`MUOS/application/Drum808/`, then open **Applications → Drum808**.

## Files

| File | What it is |
|---|---|
| `drum808.py` | The app: sound, sequencer, USB MIDI hub, screens and buttons |
| `web.py` | The web page and its API |
| `exporters.py` | `.t5s` (byte layout of the T5's `storage.cpp`, version 7) and MIDI file writers |
| `mux_launch.sh` | muOS launcher |
| `config.ini` | Settings |
| `kits/808/` | The built-in kit, synthesised by `tools/make808.py` |
| `tools/build_manual.py` | Builds the PDF manual |

The app writes `patterns.json`, `routing.json`, `buttons.json`, `web_pin.txt`, `songs/` and
`drum808.log` on the device; these are left out of git.
