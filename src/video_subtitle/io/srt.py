"""SRT parsing primitives kept separate from translation and rendering."""

import re
from pathlib import Path
from typing import Iterable, List

from ..models import Cue


TIME = r"\d{2}:\d{2}:\d{2},\d{3}"
BLOCK = re.compile(rf"^\s*(\d+)\s*\n({TIME})\s*-->\s*({TIME})(?:[^\n]*)\n([\s\S]*?)\s*$")


def parse_srt(path: Path, *, preserve_lines: bool = False) -> List[Cue]:
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        raise ValueError(f"SRT is empty: {path}")
    cues: List[Cue] = []
    for position, block in enumerate(re.split(r"\n\s*\n", raw.strip()), 1):
        match = BLOCK.match(block)
        if not match:
            raise ValueError(f"Invalid SRT block {position}: {block[:100]!r}")
        index, start, end, text = match.groups()
        if preserve_lines:
            cleaned = text
        else:
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            cleaned = re.sub(r"\\+h", " ", " ".join(lines))
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if not cleaned.strip():
            raise ValueError(f"SRT cue {index} is empty")
        cues.append(Cue(int(index), start, end, cleaned, [int(index)], cleaned))
    return cues


def format_srt(cues: Iterable[Cue]) -> str:
    blocks = []
    for number, cue in enumerate(cues, 1):
        blocks.append(f"{number}\n{cue.start} --> {cue.end}\n{cue.text}")
    return "\n\n".join(blocks) + "\n"
