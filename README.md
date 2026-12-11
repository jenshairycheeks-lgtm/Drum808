# Drum

An 808-style drum machine, pattern and song sequencer, and USB MIDI hub for the
**Anbernic RG35XX** (H700 models), on **ROCKNIX** or **muOS**. Made to work with the
T5 Sequencer and an M-VAVE FM-1. (Previously called Drum808.)

- 12 drums × 16 steps, 16 patterns, accents, song chains with song mode
- Follows the T5's MIDI clock and start/stop, or runs on its own tempo
- USB MIDI hub: routes the T5, the FM-1 and other USB MIDI gear through a powered hub
  (ALSA raw MIDI on ROCKNIX; directly through usbfs on muOS, whose kernel has no USB MIDI driver)
- Selectable sound output on the Mixer page and the web page. On ROCKNIX the FM-1 works
  as a USB sound card, so the drums can play through the FM-1's speaker
- Web page over Wi-Fi (port 8080, PIN on the screen): patterns, songs, mixer, sound output,
  routing, kit uploads
- Exports songs as T5 `.t5s` files and MIDI files, and sends them to the T5 over Wi-Fi

The user manual is in [docs](docs/T5%20and%20Drum808%20User%20Manual.pdf) (written for
Drum808 on muOS; the screens and buttons are the same).

## Install on ROCKNIX

1. Copy this folder (without `.git`, `tools` and `docs`) to the SD card as
   `/storage/roms/ports/Drum/`.
2. Copy `rocknix/Drum.sh` to `/storage/roms/ports/Drum.sh` (next to the folder).
3. Restart EmulationStation (or update the game lists) and open **Ports → Drum**.

The first start copies `rocknix/52-drum.conf` into PipeWire's settings and restarts it:
USB sound cards keep their own volume at full (the FM-1 is silent otherwise) and
PipeWire's MIDI bridge is turned off so Drum can use the USB MIDI devices itself.

## Install on muOS

Copy this folder (without `.git`, `tools` and `docs`) to the muOS SD card as
`MUOS/application/Drum/`, then open **Applications → Drum**.
muOS can't use the FM-1 as a sound card (its kernel has no USB audio driver), so the
drums play from the RG35XX.

## Sound output

Mixer page (SELECT+L1): the top row is **OUTPUT**. LEFT/RIGHT picks an output, X goes back
to the default. The choice is remembered in `audio.json`; if that output isn't plugged in,
the default is used until it is.

## Files

| File | What it is |
|---|---|
| `drum.py` | The app: sound, sound output, sequencer, USB MIDI hub, screens and buttons |
| `web.py` | The web page and its API |
| `exporters.py` | `.t5s` (byte layout of the T5's `storage.cpp`, version 7) and MIDI file writers |
| `rocknix/Drum.sh` | ROCKNIX launcher (goes in `ports/`) |
| `rocknix/52-drum.conf` | PipeWire settings the ROCKNIX launcher installs |
| `mux_launch.sh` | muOS launcher |
| `config.ini` | Settings |
| `kits/808/`, `kits/Vintage/` | The built-in kits, synthesised by `tools/make808.py` and `tools/make_vintage.py` |
| `tools/build_manual.py` | Builds the PDF manual |

The app writes `patterns.json`, `routing.json`, `channel_map.json`, `buttons.json`,
`audio.json`, `web_pin.txt`, `songs/` and `drum.log` on the device; these are left out of git.
