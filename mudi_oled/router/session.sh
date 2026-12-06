#!/bin/sh
# Purpose: Run the temporary writer and verify stock MCU service recovery.
set -eu

workdir=$1
watchdog_seconds=$2
version=${3:-}
audio_lead=${4:-0}
service=/etc/init.d/mcu
lock=/tmp/mudi-oled-player.lock
worker=
watchdog=
restore_needed=0

mkdir "$lock" || {
    echo 'An OLED playback session already owns the router' >&2
    rm -rf -- "$workdir"
    exit 1
}

restore_stock() {
    "$service" start || return 1
    attempt=0
    while [ "$attempt" -lt 5 ]; do
        if "$service" status >/dev/null 2>&1 && reply=$(ubus -t 5 call mcu version 2>/dev/null); then
            if [ -z "$version" ] || [ "$(printf '%s' "$reply" | jsonfilter -e '@.version')" = "$version" ]; then
                sha256sum -c "$workdir/mcu.sha256" || return 1
                printf 'Stock MCU service restored %s\n' "$reply"
                return 0
            fi
        fi
        attempt=$((attempt + 1))
        sleep 1
    done
    echo 'Stock MCU service did not answer its version check' >&2
    return 1
}

cleanup() {
    rc=$?
    trap - EXIT HUP INT TERM
    if [ -n "$worker" ]; then
        kill "$worker" 2>/dev/null || true
        wait "$worker" 2>/dev/null || true
    fi
    if [ "$restore_needed" = 1 ] && ! restore_stock; then
        # Keep the watchdog armed if the immediate restore fails.
        exit 1
    fi
    if [ -n "$watchdog" ]; then
        rm -f "$lock/restore"
        kill "$watchdog" 2>/dev/null || true
        wait "$watchdog" 2>/dev/null || true
    fi
    rm -f "$lock/restore" "$lock/worker"
    rmdir "$lock"
    rm -rf -- "$workdir"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

[ "$(uci -q get mcu.global.power_saveing)" = 0 ] || {
    echo 'Disable OLED power saving before playback' >&2
    exit 1
}
"$service" status
attempt=0
while :; do
    current=$(ubus -t 5 call mcu version 2>/dev/null) || current=
    detected=$(printf '%s' "$current" | jsonfilter -e '@.version' 2>/dev/null) || detected=
    [ -n "$detected" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 3 ]; then
        echo 'Could not read MCU firmware version' >&2
        exit 1
    fi
    sleep 1
done
if [ -n "$version" ] && [ "$detected" != "$version" ]; then
    echo 'Unexpected MCU firmware version' >&2
    exit 1
fi
device=$(uci -q get glconfig.mcu.dev)
baud=$(uci -q get glconfig.mcu.baudrate)
[ -c "$device" ]
sha256sum /usr/bin/mcu > "$workdir/mcu.sha256"

touch "$lock/restore"
(
    trap '' HUP
    sleep "$watchdog_seconds"
    if [ -f "$lock/restore" ]; then
        if [ -s "$lock/worker" ] && read -r pid < "$lock/worker" &&
            tr '\000' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$workdir/display.lua"; then
            kill "$pid" 2>/dev/null || true
        fi
        if restore_stock; then
            rm -f "$lock/restore" "$lock/worker"
            rmdir "$lock"
            rm -rf -- "$workdir"
        fi
    fi
) </dev/null >/dev/null 2>&1 &
watchdog=$!
restore_needed=1
"$service" stop
attempt=0
while [ -e /tmp/mcu.lock ]; do
    attempt=$((attempt + 1))
    [ "$attempt" -lt 10 ] || { echo 'Stock service retained the UART lock' >&2; exit 1; }
    sleep 1
done
/usr/bin/eco "$workdir/display.lua" "$device" "$baud" "$workdir/video.frames" "$audio_lead" &
worker=$!
printf '%s\n' "$worker" > "$lock/worker"
wait "$worker"
worker=
