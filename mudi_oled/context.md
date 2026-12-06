# Purpose

Host CLI and router runtime for the GL-E750 OLED.

- `__init__.py` declares the Python package.
- `cli.py` dispatches rendering, playback, and glyph mask extraction.
- `config.py` validates the TOML configuration.
- `render.py` renders source video into hex glyph frames.
- `play.py` stages frames over SSH and starts local audio.
- `router/` contains the temporary UART writer and stock service lifecycle.
