"""Command-line entry point for offline rendering and OLED playback."""

import argparse
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from .config import Config
from .play import play
from .render import extract_font, render_video


def main():
    parser = argparse.ArgumentParser(prog="mudi-oled", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    render = commands.add_parser(
        "render", help="Render a video into a portable frame stream"
    )
    render.add_argument("config", type=Path)
    render.add_argument("output", type=Path)
    player = commands.add_parser(
        "play", help="Play a video or an existing frame stream"
    )
    player.add_argument("config", type=Path)
    player.add_argument("--frames", type=Path, help="Use a previously rendered stream")
    player.add_argument(
        "--comparison",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Show the source video in a synchronized desktop window",
    )
    font = commands.add_parser(
        "extract-font", help="Extract glyph masks from a local firmware image"
    )
    font.add_argument("firmware", type=Path)
    font.add_argument("output", type=Path)
    font.add_argument("--offset", type=lambda value: int(value, 0), default=0x998A)
    args = parser.parse_args()
    try:
        if args.command == "extract-font":
            extract_font(args.firmware, args.output, args.offset)
            return
        config = Config.load(args.config)
        if args.command == "play" and args.comparison is not None:
            config = replace(config, comparison=args.comparison)
        if args.command == "render":
            count = render_video(config, args.output)
            print(f"Rendered {count} source frames at {config.render.fps} fps")
        elif args.frames is not None:
            play(config, args.frames)
        else:
            with tempfile.TemporaryDirectory(prefix="mudi-render-") as directory:
                frames = Path(directory) / "video.frames"
                count = render_video(config, frames)
                print(
                    f"Rendered {count} source frames at {config.render.fps} fps",
                    flush=True,
                )
                play(config, frames)
    except (
        OSError,
        TypeError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as err:
        parser.exit(1, f"mudi-oled: {err}\n")


if __name__ == "__main__":
    main()
