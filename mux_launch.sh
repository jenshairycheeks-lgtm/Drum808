#!/bin/sh
# HELP: Drum machine played over USB MIDI from the T5
# ICON: app
# GRID: Drum

[ -f /opt/muos/script/var/func.sh ] && . /opt/muos/script/var/func.sh

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1
type SETUP_APP >/dev/null 2>&1 && SETUP_APP "python3" ""

python3 "$APP_DIR/drum.py" 2>>"$APP_DIR/drum_errors.txt"
sync
