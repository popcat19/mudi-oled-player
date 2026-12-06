"""Stage a frame stream over SSH and cue local mpv audio."""

import json
import math
import re
import shlex
import socket
import subprocess
import tarfile
import tempfile
import time
from contextlib import ExitStack, suppress
from pathlib import Path

from .config import validate_glyphs
from .render import MAGIC


def frame_duration(path):
    with path.open() as stream:
        magic, fps, depth = stream.readline().split()
        fps, depth = int(fps), int(depth)
        if magic != MAGIC or not 1 <= fps <= 30 or depth not in (1, 2):
            raise ValueError("invalid frame stream header")
        count = 0
        for row in stream:
            row = row.rstrip("\n")
            if not re.fullmatch(r"[0-9a-f]{128}", row):
                raise ValueError(f"invalid glyph row {count + 1}")
            validate_glyphs(bytes.fromhex(row))
            count += 1
        if not count or count % depth:
            raise ValueError("incomplete frame stream")
    return count / (fps * depth)


def terminate(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def cue_audio(stack, config, duration):
    socket_path = (
        Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mudi-audio-")))
        / "mpv.sock"
    )
    device = (
        [] if config.audio_device is None else [f"--audio-device={config.audio_device}"]
    )
    audio = subprocess.Popen(
        [
            "mpv",
            "--no-config",
            "--no-video",
            "--pause",
            "--no-terminal",
            f"--volume={config.audio_volume}",
            f"--start={config.start}",
            f"--length={duration}",
            *device,
            f"--input-ipc-server={socket_path}",
            str(config.source.resolve()),
        ]
    )
    stack.callback(terminate, audio)
    control = stack.enter_context(socket.socket(socket.AF_UNIX))
    control.settimeout(3)
    for _ in range(100):
        if audio.poll() is not None:
            raise RuntimeError("mpv exited during startup")
        try:
            control.connect(str(socket_path))
            break
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(0.03)
    else:
        raise RuntimeError("mpv did not open its control socket")
    ipc = stack.enter_context(control.makefile("rwb"))

    def command(*args):
        ipc.write(json.dumps({"command": args, "request_id": 1}).encode() + b"\n")
        ipc.flush()
        for row in ipc:
            reply = json.loads(row)
            if reply.get("request_id") == 1:
                return reply
        raise RuntimeError("mpv closed its control socket")

    for _ in range(50):
        track = command("get_property", "current-tracks/audio").get("data")
        position = command("get_property", "time-pos").get("data")
        if track and position is not None and abs(position - config.start) < 0.25:
            return audio, command
        time.sleep(0.05)
    raise RuntimeError("mpv did not cue the requested audio position")


def play(config, frames):
    if config.host is None:
        raise ValueError("router.host is required for playback")
    duration = frame_duration(frames)
    ssh = [
        "ssh",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=5",
        config.host,
    ]
    remote = subprocess.check_output(
        ssh + ["mktemp -d /tmp/mudi-oled.XXXXXXXX"], text=True
    ).strip()
    if not re.fullmatch(r"/tmp/mudi-oled\.[A-Za-z0-9]+", remote):
        raise RuntimeError("router returned an unexpected temporary directory")
    handed_off = False
    try:
        scripts = Path(__file__).with_name("router")
        with tempfile.TemporaryFile() as bundle:
            with tarfile.open(
                fileobj=bundle, mode="w", format=tarfile.USTAR_FORMAT
            ) as archive:
                archive.add(scripts / "session.sh", arcname="session.sh")
                archive.add(scripts / "display.lua", arcname="display.lua")
                archive.add(frames, arcname="video.frames")
            bundle.seek(0)
            subprocess.run(ssh + [f"tar -xf - -C {remote}"], stdin=bundle, check=True)
        with ExitStack() as stack:
            audio = command = None
            if config.audio:
                audio, command = cue_audio(stack, config, duration)
            offset = config.audio_offset_ms if config.audio else 0
            remote_command = shlex.join(
                [
                    "sh",
                    f"{remote}/session.sh",
                    remote,
                    str(math.ceil(duration) + 35),
                    config.mcu_version or "",
                    str(max(0, -offset) / 1000),
                ]
            )
            router = subprocess.Popen(
                ssh + [remote_command], stdout=subprocess.PIPE, text=True
            )
            stack.callback(terminate, router)
            handed_off = True
            started = audio_started = False
            cue = "Audio cue" if offset < 0 else "Playback started"
            for line in router.stdout:
                print(line, end="", flush=True)
                event = line.strip()
                if event == "Playback started":
                    started = True
                if event == cue and command is not None and not audio_started:
                    if offset > 0:
                        time.sleep(offset / 1000)
                    start = time.monotonic()
                    if (
                        command("set_property", "pause", False).get("error")
                        != "success"
                    ):
                        raise RuntimeError("mpv did not start playback")
                    audio_started = True
                    print(
                        f"Audio unpause acknowledged in {(time.monotonic() - start) * 1000:.0f} ms after the command",
                        flush=True,
                    )
            if router.wait() or not started:
                raise RuntimeError("router playback or stock service recovery failed")
            if audio is not None and (not audio_started or audio.wait(timeout=10)):
                raise RuntimeError("mpv playback failed")
    finally:
        if not handed_off:
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(ssh + [f"rm -rf -- {remote}"], check=False, timeout=10)
