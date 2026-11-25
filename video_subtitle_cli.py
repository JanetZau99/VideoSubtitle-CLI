#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compatibility entry point for the packaged subtitle CLI."""

from pathlib import Path
import sys


SRC_ROOT = Path(__file__).resolve().parent / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from video_subtitle.cli import run  # noqa: E402


if __name__ == "__main__":
    run()
