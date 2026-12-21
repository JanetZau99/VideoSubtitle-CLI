"""Shared data models used by the subtitle pipeline stages."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Cue:
    index: int
    start: str
    end: str
    text: str
    source_indices: List[int] = field(default_factory=list)
    original_text: str = ""
    change_reason: str = ""


@dataclass
class Style:
    play_res_x: int = 1920
    play_res_y: int = 1080
    source_font: str = "Arial"
    target_font: str = "Microsoft YaHei"
    source_size: int = 56
    target_size: int = 54
    source_color: str = "#FFFFFF"
    target_color: str = "#F4D27A"
    outline_color: str = "#000000"
    back_color: str = "#000000"
    outline: int = 3
    shadow: int = 0
    margin_l: int = 140
    margin_r: int = 140
    margin_v: int = 95
    alignment: int = 2
    bold_source: bool = False
    bold_target: bool = False
    italic_source: bool = False
    italic_target: bool = False
    spacing: int = 0


@dataclass(frozen=True)
class GlossaryEntry:
    source: str
    target: str
    note: str = ""
    version: str = ""

@dataclass
class ClipSpec:
    index: int
    start_ms: int
    end_ms: int
    title: Optional[str] = None
    line_number: Optional[int] = None

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


Clipspec = ClipSpec  # Backwards-compatible import
