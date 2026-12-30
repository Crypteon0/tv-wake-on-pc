"""Thin entrypoint for both Python execution and PyInstaller .exe builds."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure src/ is importable when run directly without pip install -e .
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from tvwake.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
