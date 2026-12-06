"""Load and validate the declarative playback config."""

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

METHODS = ("shadow-detail", "hybrid", "ascii", "contrast", "contour", "mask-fit")


@dataclass(frozen=True)
class Render:
    method: str = "shadow-detail"
    fps: int = 8
    phases: int = 1
    ramp: str = "202e3a2b2340"
    edge_glyph: str = "aa"
    edge_threshold: int = 20
    edge_upper_max: int = 80
    edge_lower_min: int = 180
    glyphs: str | None = None
    shadow_cutoff: int = 80
    shadow_min_mean: int = 112
    phase_pixel_budget: int = 64
    font: Path | None = None

    def __post_init__(self):
        if type(self.fps) is not int or not 1 <= self.fps <= 30:
            raise ValueError("render.fps must be an integer from 1 to 30")
        if type(self.phases) is not int or self.phases not in (1, 2):
            raise ValueError("render.phases must be 1 or 2")
        if self.method not in METHODS:
            raise ValueError(f"render.method must be one of {', '.join(METHODS)}")
        palettes = (self.ramp, self.edge_glyph)
        if self.glyphs is not None:
            palettes += (self.glyphs,)
        for value in palettes:
            if not isinstance(value, str) or not bytes.fromhex(value):
                raise ValueError("render glyph palettes must be nonempty hex strings")
            validate_glyphs(bytes.fromhex(value))
        edge = bytes.fromhex(self.edge_glyph)
        validate_glyphs(edge)
        if len(edge) != 1:
            raise ValueError("render.edge_glyph must be one byte")
        if type(self.edge_threshold) is not int or not 1 <= self.edge_threshold <= 255:
            raise ValueError("render.edge_threshold must be an integer from 1 to 255")
        for key in (
            "edge_upper_max",
            "edge_lower_min",
            "shadow_cutoff",
            "shadow_min_mean",
        ):
            threshold = getattr(self, key)
            if type(threshold) is not int or not 0 <= threshold <= 255:
                raise ValueError(f"render.{key} must be an integer from 0 to 255")
        if (
            type(self.phase_pixel_budget) is not int
            or not 0 <= self.phase_pixel_budget <= 256
        ):
            raise ValueError(
                "render.phase_pixel_budget must be an integer from 0 to 256"
            )
        if (
            self.phases == 2 or self.method in ("contour", "mask-fit")
        ) and self.font is None:
            raise ValueError("render.font is required for mask-based rendering")


def validate_glyphs(glyphs):
    if any(
        not (32 <= glyph <= 126 or glyph in (0xA2, 0xAA, 0xAB)) or glyph in (34, 92)
        for glyph in glyphs
    ):
        raise ValueError("glyph payload contains an unsupported byte")


@dataclass(frozen=True)
class Config:
    source: Path
    start: float
    duration: float | None
    render: Render
    host: str | None
    mcu_version: str | None
    audio: bool
    audio_device: str | None
    audio_volume: int
    audio_offset_ms: int = 0
    comparison: bool = False

    @classmethod
    def load(cls, path: Path):
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        sections = {
            "media": {"path", "start", "duration", "comparison"},
            "render": set(Render.__dataclass_fields__),
            "router": {"host", "mcu_version"},
            "audio": {"enabled", "device", "volume", "offset_ms"},
        }
        if data.keys() - sections.keys():
            raise ValueError(
                f"unknown config sections: {sorted(data.keys() - sections.keys())}"
            )
        for section, keys in sections.items():
            values = data.get(section, {})
            if not isinstance(values, dict) or values.keys() - keys:
                raise ValueError(f"invalid keys in [{section}]")
        media = data.get("media", {})
        if not isinstance(media.get("path"), str) or not media["path"]:
            raise ValueError("media.path is required")
        comparison = media.get("comparison", False)
        if type(comparison) is not bool:
            raise ValueError("media.comparison must be boolean")
        start = media.get("start", 0)
        duration = media.get("duration")
        if type(start) not in (int, float) or not math.isfinite(start) or start < 0:
            raise ValueError("media.start must be finite and nonnegative")
        if duration is not None and (
            type(duration) not in (int, float)
            or not math.isfinite(duration)
            or duration <= 0
        ):
            raise ValueError("media.duration must be finite and positive")
        renderer = data.get("render", {})
        if "font" in renderer:
            renderer["font"] = path.parent / renderer["font"]
        router = data.get("router", {})
        audio = data.get("audio", {})
        host = router.get("host")
        mcu_version = router.get("mcu_version")
        device = audio.get("device")
        for value in (host, mcu_version, device):
            if value is not None and (
                not isinstance(value, str) or not value or "\n" in value
            ):
                raise ValueError(
                    "router and audio device settings must be nonempty strings"
                )
        if host and (host.startswith("-") or any(c.isspace() for c in host)):
            raise ValueError("router.host must be an SSH alias or user@host")
        enabled, volume = audio.get("enabled", False), audio.get("volume", 100)
        if (
            type(enabled) is not bool
            or type(volume) is not int
            or not 0 <= volume <= 100
        ):
            raise ValueError(
                "audio.enabled must be boolean and audio.volume an integer from 0 to 100"
            )
        offset = audio.get("offset_ms", 0)
        if type(offset) is not int or not -5000 <= offset <= 5000:
            raise ValueError("audio.offset_ms must be an integer from -5000 to 5000")
        return cls(
            path.parent / media["path"],
            start,
            duration,
            Render(**renderer),
            host,
            mcu_version,
            enabled,
            device,
            volume,
            offset,
            comparison,
        )
