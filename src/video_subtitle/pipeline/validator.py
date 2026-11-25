"""Structural and translation QA checks."""

import re
from typing import Any, Dict, List, Optional

from ..models import Cue, GlossaryEntry
from .segmenter import srt_seconds


MIN_REVIEW_DURATION = 1.5
MAX_REVIEW_DURATION = 5.5
MAX_TARGET_CHARS = 52
MAX_TARGET_CPS = 14.0
MAX_SOURCE_CHARS = 90
VERIFY_MARKERS = ("[VERIFY]", "[\u5f85\u6838\u5b9e]")


def number_tokens(text: str) -> List[str]:
    return re.findall(r"\d+(?:[.,]\d+)?%?", text)


def subtitle_quality_issues(
    cues: List[Cue],
    translated: List[str],
    source_cues: Optional[List[Cue]] = None,
    glossary: Optional[List[GlossaryEntry]] = None,
) -> List[Dict[str, Any]]:
    if len(cues) != len(translated):
        raise ValueError(f"Subtitle and translation counts differ: {len(cues)} != {len(translated)}")
    issues: List[Dict[str, Any]] = []

    def add(index: int, category: str, severity: str, message: str) -> None:
        issues.append({"subtitle_index": index, "category": category, "severity": severity, "message": message})

    if [cue.index for cue in cues] != list(range(1, len(cues) + 1)):
        add(0, "index", "error", "Output subtitle indexes are not consecutive")
    if source_cues is not None and [cue.index for cue in source_cues] != list(range(1, len(source_cues) + 1)):
        add(0, "source_index", "error", "Original cue indexes are not consecutive")

    seen_source_ids: List[int] = []
    for position, (cue, target) in enumerate(zip(cues, translated), 1):
        duration = srt_seconds(cue.end) - srt_seconds(cue.start)
        if duration <= 0:
            add(position, "timeline", "error", "End time is not later than start time")
        elif duration < MIN_REVIEW_DURATION:
            add(position, "duration", "review", f"Duration {duration:.2f}s is below {MIN_REVIEW_DURATION:.1f}s")
        elif duration > MAX_REVIEW_DURATION:
            add(position, "duration", "review", f"Duration {duration:.2f}s exceeds {MAX_REVIEW_DURATION:.1f}s")
        if not cue.text.strip():
            add(position, "empty_source", "error", "Source subtitle is empty")
        if not target.strip():
            add(position, "empty_target", "error", "Target translation is empty")
        target_length = len(re.sub(r"\s+", "", target))
        if target_length > MAX_TARGET_CHARS:
            add(position, "target_length", "review", f"Target character count {target_length} exceeds {MAX_TARGET_CHARS}")
        if duration > 0 and target_length / duration > MAX_TARGET_CPS:
            add(position, "cps", "review", f"Target CPS {target_length / duration:.1f} exceeds {MAX_TARGET_CPS:.1f}")
        if len(cue.text) > MAX_SOURCE_CHARS:
            add(position, "source_length", "review", f"Source character count {len(cue.text)} exceeds {MAX_SOURCE_CHARS}")
        if any(marker in target or marker in cue.text for marker in VERIFY_MARKERS):
            add(position, "uncertain", "review", "Subtitle contains a [VERIFY] marker")
        missing_numbers = [value for value in number_tokens(cue.text) if value not in number_tokens(target)]
        if missing_numbers:
            add(position, "number", "review", f"Translation may omit numbers: {', '.join(missing_numbers)}")
        for entry in glossary or []:
            if entry.source.casefold() in cue.text.casefold() and entry.target not in target:
                add(position, "terminology", "review", f"Glossary term not applied: {entry.source} -> {entry.target}")
        if position > 1:
            previous = cues[position - 2]
            gap = srt_seconds(cue.start) - srt_seconds(previous.end)
            if gap < -0.001:
                add(position, "overlap", "error", f"Overlaps the previous subtitle by {abs(gap):.3f}s")
            elif gap > 2.5:
                add(position, "gap", "warning", f"Gap after previous subtitle is {gap:.2f}s; confirm that it is natural")
            if cue.text.casefold() == previous.text.casefold() or target.strip() == translated[position - 2].strip():
                add(position, "duplicate", "review", "Duplicates the previous subtitle")
        seen_source_ids.extend(cue.source_indices)

    if source_cues is not None:
        expected = {cue.index for cue in source_cues}
        seen = set(seen_source_ids)
        missing = sorted(expected - seen)
        duplicated = sorted({value for value in seen_source_ids if seen_source_ids.count(value) > 1})
        unexpected = sorted(seen - expected)
        if missing:
            add(0, "coverage", "error", f"Original cues are not covered: {missing[:20]}")
        if duplicated:
            add(0, "coverage", "error", f"Original cues are used more than once: {duplicated[:20]}")
        if unexpected:
            add(0, "coverage", "error", f"Unknown original cue IDs were found: {unexpected[:20]}")
    return issues
