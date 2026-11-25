"""Semantic/time-based subtitle segmentation."""

import re
from typing import List, Optional

from ..models import Cue


SEGMENTATION_CONFIG = {
    "version": "dp-v1",
    "target_duration": 3.6,
    "max_duration": 5.6,
    "max_cues": 7,
    "max_chars": 130,
}


def srt_ms(value: str) -> int:
    hh, mm, ss, ms = map(int, re.split(r"[:,]", value))
    return ((hh * 60 + mm) * 60 + ss) * 1000 + ms


def srt_seconds(value: str) -> float:
    return srt_ms(value) / 1000.0


def clean_text(text: str) -> str:
    text = re.sub(r"\\+h", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def segment_cues(cues: List[Cue]) -> List[Cue]:
    """Merge ASR cues while preserving source cue IDs and timing boundaries."""
    n = len(cues)
    dp = [float("inf")] * (n + 1)
    edge: List[Optional[int]] = [None] * (n + 1)
    dp[n] = 0
    for i in range(n - 1, -1, -1):
        for j in range(i, min(n, i + SEGMENTATION_CONFIG["max_cues"])):
            duration = srt_seconds(cues[j].end) - srt_seconds(cues[i].start)
            if duration > SEGMENTATION_CONFIG["max_duration"] and j > i:
                break
            text = clean_text(" ".join(c.text for c in cues[i : j + 1]))
            if len(text) > SEGMENTATION_CONFIG["max_chars"] and j > i:
                break
            cost = ((duration - SEGMENTATION_CONFIG["target_duration"]) / 2.5) ** 2
            cost += max(0, 2.0 - duration) * 3.1
            cost += max(0, duration - 5.1) * 8
            if duration > 5.55:
                cost += 40
            if len(text) > 90:
                cost += (len(text) - 90) / 8
            if re.search(r"[.!?][\"']?$", text):
                cost -= 1.3
            elif re.search(r"[,;:][\"']?$", text):
                cost -= 0.5
            elif re.search(r"\b(and|but|because|though|that|which|of|to|for|the|a)$", text, re.I):
                cost += 1.8
            if j + 1 < n and srt_seconds(cues[j + 1].start) - srt_seconds(cues[j].end) > 0.32:
                cost -= 0.35
            candidate = dp[j + 1] + cost + 0.5
            if candidate < dp[i]:
                dp[i] = candidate
                edge[i] = j + 1

    result: List[Cue] = []
    i = 0
    while i < n:
        j = edge[i]
        if j is None:
            raise RuntimeError(f"Unable to segment subtitles near source cue {i}")
        group = cues[i:j]
        text = clean_text(" ".join(c.text for c in group))
        result.append(Cue(
            index=len(result) + 1,
            start=group[0].start,
            end=group[-1].end,
            text=text,
            source_indices=[source_id for cue in group for source_id in cue.source_indices],
            original_text=text,
            change_reason="resegmented" if len(group) > 1 else "",
        ))
        i = j
    return result
