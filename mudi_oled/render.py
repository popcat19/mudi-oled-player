"""Render grayscale video with the GL-E750 character grid."""

import json
import subprocess
from contextlib import ExitStack, contextmanager
from pathlib import Path

WIDTH, HEIGHT = 128, 64
CELL_WIDTH, CELL_HEIGHT = 8, 16
FONT_BYTES = bytes(range(32, 127)) + bytes((0xA2, 0xAA, 0xAB))
SHADOW_PALETTE = bytes(glyph for glyph in FONT_BYTES if glyph not in (34, 92))
STROKE_PALETTE = b" .,:;!+-_=|/()[]<>#@*\xa2\xaa\xab"
MAGIC = "mudi-oled-v1"


def cells(frame):
    for y in range(0, HEIGHT, CELL_HEIGHT):
        for x in range(0, WIDTH, CELL_WIDTH):
            yield b"".join(
                frame[row * WIDTH + x : row * WIDTH + x + CELL_WIDTH]
                for row in range(y, y + CELL_HEIGHT)
            )


def density(light, ramp):
    return ramp[round(light * (len(ramp) - 1) / 255)]


def legacy_frame(samples, render, ramp, edge):
    return bytes(
        edge
        if render.method != "ascii"
        and upper <= render.edge_upper_max
        and lower >= render.edge_lower_min
        else density((upper + lower) / 2, ramp)
        for row in range(0, len(samples), 32)
        for upper, lower in zip(samples[row : row + 16], samples[row + 16 : row + 32])
    )


def cell_glyph(cell, render, ramp, edge, masks):
    light = sum(cell) / len(cell)
    fill = density(light, ramp)
    if render.method == "contrast":
        midpoint = len(cell) // 2
        difference = (sum(cell[midpoint:]) - sum(cell[:midpoint])) / midpoint
        return (
            edge if 24 <= light <= 231 and difference >= render.edge_threshold else fill
        )

    if light < 24 or light > 231 or max(cell) - min(cell) < 96:
        return fill
    if render.method == "contour":

        def overlap(mask):
            return (
                sum(cell[pixel] - 160 for pixel in mask) / len(mask) ** 0.5
                if mask
                else 0
            )

        best = max(masks, key=lambda glyph: overlap(masks[glyph]))
        return best if overlap(masks[best]) > 0 else fill

    # Squared error relative to leaving the cell dark.
    return min(
        masks, key=lambda glyph: sum(255 - 2 * cell[pixel] for pixel in masks[glyph])
    )


def shadow_options(font, baseline, palette):
    return {
        glyph: [
            (
                candidate,
                font[candidate],
                sum(1 << pixel for pixel in font[candidate] - font[glyph]),
            )
            for candidate in palette
            if len(font[glyph]) - 4 <= len(font[candidate]) <= len(font[glyph]) + 8
        ]
        for glyph in baseline
    }


def shadow_frame(first, pixel_cells, render, font, options):
    revised = bytearray(first)
    for index, (glyph, cell) in enumerate(zip(first, pixel_cells, strict=True)):
        if not render.shadow_min_mean * len(cell) <= sum(cell) <= 224 * len(cell):
            continue
        if max(cell) - min(cell) < 96:
            continue
        dark = sum(
            1 << pixel
            for pixel, brightness in enumerate(cell)
            if brightness < render.shadow_cutoff
        )
        best_score = (
            sum(cell[pixel] for pixel in font[glyph]) - 128 * len(font[glyph]) + 150
        )
        for candidate, mask, added in options[glyph]:
            if dark & added:
                continue
            score = sum(cell[pixel] for pixel in mask) - 128 * len(mask)
            if score > best_score:
                best_score = score
                revised[index] = candidate
    return revised


def load_font(path):
    """Read a JSON mapping from hex byte to 16 strings of eight binary pixels."""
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
    blob = firmware.read_bytes()
    if offset < 0 or offset + (max(FONT_BYTES) - 31) * 16 > len(blob):
        raise ValueError("font table lies outside the supplied firmware")
    glyphs = {}
    for glyph in FONT_BYTES:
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


def phase_options(masks, glyphs, alternates):
    return {
        glyph: [
            (alternate, added)
            for alternate in alternates
            if masks[glyph] < masks[alternate]
            and len(added := masks[alternate] - masks[glyph]) <= 20
        ]
        for glyph in glyphs
    }


def second_phase(first, pixel_cells, options, budget, shadow_cutoff=0):
    candidates = []
    for index, (glyph, cell) in enumerate(zip(first, pixel_cells, strict=True)):
        if min(cell) >= 96 or max(cell) <= 160:
            continue
        for alternate, added in options[glyph]:
            if shadow_cutoff and any(cell[pixel] < shadow_cutoff for pixel in added):
                continue
            gain = sum(4 * cell[pixel] - 355 for pixel in added)
            if gain > 0:
                candidates.append((gain, index, alternate, len(added)))
    second = bytearray(first)
    remaining = budget
    changed = set()
    for _, index, alternate, pixels in sorted(candidates, reverse=True):
        if index not in changed and pixels <= remaining:
            second[index] = alternate
            changed.add(index)
            remaining -= pixels
    return second


@contextmanager
def samples(config, width, height):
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
        f"fps={config.render.fps},scale={width}:{height}:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as video:

        def frames():
            while frame := video.stdout.read(width * height):
                if len(frame) != width * height:
                    raise ValueError("ffmpeg returned a partial video frame")
                yield frame
            if video.wait():
                raise ValueError("ffmpeg could not decode the video")

        try:
            yield frames()
        finally:
            if video.poll() is None:
                video.terminate()


def render_video(config, output):
    render = config.render
    ramp = bytes.fromhex(render.ramp)
    edge = bytes.fromhex(render.edge_glyph)[0]
    shadow = render.method == "shadow-detail"
    legacy = shadow or render.method in ("hybrid", "ascii")
    fitted = render.method in ("contour", "mask-fit")
    phased = render.phases == 2
    palette = dict.fromkeys(
        bytes.fromhex(render.glyphs)
        if render.glyphs is not None
        else SHADOW_PALETTE
        if shadow
        else STROKE_PALETTE
    )
    masks = {}
    if shadow or fitted or phased:
        if render.font is None:
            raise ValueError(
                'render.font is required for shadow-detail. Use extract-font or select method = "hybrid".'
            )
        font = load_font(render.font)
        baseline = set(ramp)
        if shadow or render.method in ("hybrid", "contrast"):
            baseline.add(edge)
        needed = baseline | palette.keys()
        if missing := needed - font.keys():
            raise ValueError(
                f"font is missing glyph bytes: {bytes(sorted(missing)).hex(' ')}"
            )
        masks = {glyph: font[glyph] for glyph in palette}
        if shadow:
            replacements = shadow_options(font, baseline, palette)
        if phased:
            options = phase_options(font, needed, palette)

    count = 0
    with ExitStack() as stack:
        sizes = (16, 8) if legacy else (WIDTH, HEIGHT)
        stream = stack.enter_context(samples(config, *sizes))
        if legacy and (shadow or phased):
            fine = stack.enter_context(samples(config, WIDTH, HEIGHT))
            pairs = zip(stream, fine, strict=True)
        else:
            pairs = ((frame, frame) for frame in stream)
        with output.open("w") as target:
            target.write(f"{MAGIC} {render.fps} {render.phases}\n")
            for frame, full_frame in pairs:
                if legacy:
                    first = legacy_frame(frame, render, ramp, edge)
                else:
                    first = bytes(
                        cell_glyph(cell, render, ramp, edge, masks)
                        for cell in cells(full_frame)
                    )
                if shadow:
                    first = shadow_frame(
                        first, cells(full_frame), render, font, replacements
                    )
                target.write(first.hex() + "\n")
                if phased:
                    second = second_phase(
                        first,
                        cells(full_frame),
                        options,
                        render.phase_pixel_budget,
                        render.shadow_cutoff if shadow else 0,
                    )
                    target.write(second.hex() + "\n")
                count += 1
    if not count:
        raise ValueError("ffmpeg did not produce a playable frame stream")
    return count
