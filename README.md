# Mudi OLED Player

Play a local video on the built-in OLED of a GL.iNet GL-E750 (Mudi) with optional audio on the computer running the player. The renderer maps video to the MCU's 16×4 grid of 8×16 glyphs. The default 8 fps preserves the source timeline, and the player skips missed write deadlines.

## Setup

Use Python 3.11 or newer, FFmpeg for rendering, OpenSSH for playback, and mpv for audio. The router needs GL.iNet's stock MCU service and `eco`. The tested device runs GL.iNet 4.3.31 with MCU V 2.0.8.

```sh
python3 -m pip install .
cp examples/shadow-detail.toml local.toml
mudi-oled extract-font e750-mcu.bin glyphs.json
```

Set `media.path` and `router.host` in `local.toml`. The default shadow-detail profile uses a local `glyphs.json` generated from the public GL-E750 MCU 1.0.7 image or a set of masks captured from your own display. The [original hybrid profile](examples/hybrid.toml) works without glyph masks. Set up key-based root SSH and verify the router's host key before using the player. Disable OLED power saving for the session. Use `audio.device` to select an mpv output from `mpv --audio-device=help`, or leave it unset for the system default. Paths are relative to the TOML file.

```sh
mudi-oled play local.toml
mudi-oled render local.toml video.frames
mudi-oled play local.toml --frames video.frames
mudi-oled play local.toml --comparison
```

Use `--comparison` or set `media.comparison = true` to show the source video in a desktop window. The player cues the window before OLED playback and starts it in the same mpv session as the audio. Use `--no-comparison` to override the config for one run. When comparison and audio are both enabled, `audio.offset_ms` shifts the entire mpv session relative to the OLED.

The router stages the frame stream under `/tmp`. Playback temporarily pauses the stock MCU service and uses its configured UART and baud rate. Cleanup restarts the service and checks its firmware response and executable checksum. A watchdog attempts to restore the service if the session is interrupted. The player takes exclusive ownership of the MCU during playback, so stock OLED status updates resume afterward. The player sends a blank frame to warm up the UART before starting the video clock. By default, audio starts on the first scheduled frame write. Use `audio.offset_ms` to adjust for speaker latency and OLED scanout. Positive values delay audio, and negative values cue it ahead of the OLED. The default is `0`.

## Rendering

Choose an example config or set `render.method` in your own TOML file.

| Method | Example | Rendering behavior |
| --- | --- | --- |
| `shadow-detail` | [shadow-detail.toml](examples/shadow-detail.toml) | Default. Start with the hybrid render and add edge detail while preserving deep-shadow pixels in the font model. |
| `hybrid` | [hybrid.toml](examples/hybrid.toml) | Original Bad Apple renderer. Downsample to 16×8 and use `0xAA` for dark-to-light lower edges. |
| `ascii` | [ascii.toml](examples/ascii.toml) | Same 16×8 sampling with an ASCII brightness ramp. |
| `contrast` | [contrast.toml](examples/contrast.toml) | Initial release renderer. Use contrast between the halves of each 8×16 cell to select the lower-edge glyph. |
| `contour` | [contour.toml](examples/contour.toml) | Select directional glyphs by how closely their lit strokes follow the silhouette. |
| `mask-fit` | [mask-fit.toml](examples/mask-fit.toml) | Select glyphs for edge cells by minimizing pixel error across the whole cell. |

| Setting | Default | Effect |
| --- | --- | --- |
| `media.start` | `0` | Start time in seconds for video and audio. |
| `media.duration` | full remainder | Optional clip length in seconds. |
| `render.fps` | `8` | Number of source frames sampled per second. |
| `render.ramp` | `202e3a2b2340` | Hex-encoded glyph bytes ordered from dark to light. |
| `render.edge_glyph` | `aa` | Single byte for cells with a brighter lower half. |
| `render.edge_upper_max` / `render.edge_lower_min` | `80` / `180` | Upper and lower brightness cutoffs for `hybrid`. |
| `render.edge_threshold` | `20` | Minimum luma difference for `contrast`. |
| `render.glyphs` | 96 supported bytes for `shadow-detail`, 24 stroke glyphs for other methods | Hex-encoded candidate glyphs for the mask-based renderers and second-phase substitutions. |
| `render.shadow_cutoff` | `80` | Preserve pixels below this source luma in `shadow-detail`. |
| `render.shadow_min_mean` | `112` | Keep the hybrid glyph in cells whose mean luma falls below this value. |
| `render.phases` | `1` | One steady write or two equally spaced writes per source frame. |
| `render.font` | unset | JSON glyph masks required by `shadow-detail`, `contour`, `mask-fit`, and any two-phase profile. |
| `render.phase_pixel_budget` | `64` | Maximum extra lit pixels in the second phase according to the masks. |

The two-phase renderer keeps the selected method's glyphs in the first phase. In the second, it selects glyphs whose masks retain the original strokes and add pixels near a silhouette edge. Alternation can produce shimmer because the MCU updates glyphs sequentially. UART write counts measure transport, while visible updates depend on the MCU and OLED.

Copy `examples/two-phase.toml` for a two-phase profile and supply your own glyph masks. The following command uses the table layout found in the public GL-E750 MCU 1.0.7 image. Its masks approximate the installed 2.0.8 font. A mask map recorded from the target device can be supplied in the same format.

```sh
mudi-oled extract-font e750-mcu.bin glyphs.json
```

## Extension points

- A glyph mask map is a JSON object keyed by two-digit hex bytes. Each value is a list of 16 rows, each containing eight `0` or `1` characters. The renderer uses the same row and column order as the visible OLED.
- A frame stream begins with `mudi-oled-v1 FPS PHASES`. Every following line is exactly 128 lowercase hex characters encoding one 64-byte display write in row-major order. Two-phase streams put the two rows for each source frame next to each other. A separate renderer can produce this format for `play --frames`. When using audio, keep the config's media path and start time aligned with the pre-rendered stream.
- The stock text protocol accepts single-byte glyphs. The writer permits printable ASCII except double quote and backslash, plus the tested bytes `a2`, `aa`, and `ab`. UTF-8 sequences consume one cell per byte. The protocol details are documented by GL.iNet. [GL-E750 MCU instructions](https://github.com/gl-inet/GL-E750-MCU-instruction)

The repo contains no source video or audio, MCU firmware, extracted font table, or device-specific SSH config.
