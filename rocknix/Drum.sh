#!/bin/bash
# Drum - drum machine, pattern editor and USB MIDI hub (ROCKNIX launcher).
# Goes in /storage/roms/ports/ next to the Drum folder, so it shows under Ports.
. /etc/profile 2>/dev/null

APP_DIR="$(cd "$(dirname "$0")" && pwd)/Drum"
cd "$APP_DIR" || exit 1

# PipeWire settings for the FM-1 and USB MIDI (copied again only if they change)
CONF_DIR="${HOME:-/storage}/.config/wireplumber/wireplumber.conf.d"
if ! cmp -s "$APP_DIR/rocknix/52-drum.conf" "$CONF_DIR/52-drum.conf"; then
    mkdir -p "$CONF_DIR"
    cp "$APP_DIR/rocknix/52-drum.conf" "$CONF_DIR/52-drum.conf"
    systemctl restart wireplumber
    sleep 3
fi

python3 "$APP_DIR/drum.py" 2>>"$APP_DIR/drum_errors.txt"
sync
