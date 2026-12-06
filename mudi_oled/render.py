"""Render grayscale video with the GL-E750 character grid."""

import subprocess
from pathlib import Path

WIDTH, HEIGHT = 128, 64
CELL_WIDTH, CELL_HEIGHT = 8, 16
PHASE_GLYPHS = b" .,:;!+-_=|/()[]<>#@*\xa2\xaa\xab"
MAGIC = "mudi-oled-v1"


def cells(frame):
    for y in range(0, HEIGHT, CELL_HEIGHT):
        for x in range(0, WIDTH, CELL_WIDTH):
            yield b"".join(
                frame[row * WIDTH + x : row * WIDTH + x + CELL_WIDTH]
                for row in range(y, y + CELL_HEIGHT)
            )


def hybrid(cell, ramp, edge, threshold):
    light = sum(cell) / len(cell)
    midpoint = len(cell) // 2
    top = sum(cell[:midpoint]) / midpoint
    bottom = sum(cell[midpoint:]) / midpoint
    if 24 <= light <= 231 and bottom - top >= threshold:
        return edge
    return ramp[round(light * (len(ramp) - 1) / 255)]


def load_font(path):
    """Read a JSON mapping from hex byte to 16 strings of eight binary pixels."""
    import json

    raw = json.loads(path.read_text())
    masks = {}
    for key, rows in raw.items():
        (glyph,) = bytes.fromhex(key)
        if len(rows) != CELL_HEIGHT or any(
            len(row) != CELL_WIDTH or set(row) - {"0", "1"} for row in rows
        ):
            raise ValueError(f"invalid 8×16 mask for byte {key}")
        masks[glyph] = frozenset(i for i, bit in enumerate("".join(rows)) if bit == "1")
    return masks


def extract_font(firmware: Path, output: Path, offset: int):
    import json

    blob = firmware.read_bytes()
    if offset < 0 or offset + (max(PHASE_GLYPHS) - 31) * 16 > len(blob):
        raise ValueError("font table lies outside the supplied firmware")
    glyphs = {}
    for glyph in bytes(range(32, 127)) + bytes((0xA2, 0xAA, 0xAB)):
        start = offset + (glyph - 32) * 16
        glyphs[f"{glyph:02x}"] = [
            "".join(
                str((blob[start + (y // 8) * 8 + x] >> (7 - y % 8)) & 1)
                for x in range(8)
            )
            for y in range(16)
        ]
    if any("1" in row for row in glyphs["20"]) or not any(
        "1" in row for row in glyphs["30"]
    ):
        raise ValueError(
            "expected an empty space and a visible zero in this font table"
        )
    output.write_text(json.dumps(glyphs, indent=2) + "\n")


def phase_options(masks, glyphs):
    return {
        glyph: [
            (alternate, added)
            for alternate in PHASE_GLYPHS
            if alternate in masks
            and masks[glyph] < masks[alternate]
            and len(added := masks[alternate] - masks[glyph]) <= 20
        ]
        for glyph in glyphs
    }


def phases(frame, render, ramp, edge, options):
    first = bytearray()
    candidates = []
    for index, cell in enumerate(cells(frame)):
        glyph = hybrid(cell, ramp, edge, render.edge_threshold)
        first.append(glyph)
        if options is None or min(cell) >= 96 or max(cell) <= 160:
            continue
        for alternate, added in options[glyph]:
            gain = sum(4 * cell[pixel] - 355 for pixel in added)
            if gain > 0:
                candidates.append((gain, index, alternate, len(added)))
    yield first
    if render.phases == 1:
        return
    second = first.copy()
    remaining = render.phase_pixel_budget
    changed = set()
    for _, index, alternate, pixels in sorted(candidates, reverse=True):
        if index not in changed and pixels <= remaining:
            second[index] = alternate
            changed.add(index)
            remaining -= pixels
    yield second


def render_video(config, output):
    render = config.render
    ramp = bytes.fromhex(render.ramp)
    edge = bytes.fromhex(render.edge_glyph)[0]
    options = None
    if render.phases == 2:
        masks = load_font(render.font)
        needed = set(ramp) | {edge}
        if needed - masks.keys():
            raise ValueError("font is missing glyphs from the configured ramp or edge")
        options = phase_options(masks, needed)
    duration = [] if config.duration is None else ["-t", str(config.duration)]
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-ss",
        str(config.start),
        "-i",
        str(config.source),
        *duration,
        "-an",
        "-vf",
        f"fps={render.fps},scale={WIDTH}:{HEIGHT}:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    count = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE) as video:
        try:
            with output.open("w") as target:
                target.write(f"{MAGIC} {render.fps} {render.phases}\n")
                while frame := video.stdout.read(WIDTH * HEIGHT):
                    if len(frame) != WIDTH * HEIGHT:
                        raise ValueError("ffmpeg returned a partial video frame")
                    for phase in phases(frame, render, ramp, edge, options):
                        target.write(phase.hex() + "\n")
                    count += 1
            if video.wait() or not count:
                raise ValueError("ffmpeg did not produce a playable frame stream")
        finally:
            if video.poll() is None:
                video.terminate()
    return count
