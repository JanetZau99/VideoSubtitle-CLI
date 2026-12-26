"""Shared time conversions for clips, SRT and ASS."""
import re


def parse_time_ms(value: str) -> int:
    """Accept seconds, MM:SS or HH:MM:SS with up to three decimal places."""
    value = value.strip()
    if not re.fullmatch(r"(?:[0-9]+:){0,2}[0-9]+(?:\.[0-9]{1,3})?", value):
        raise ValueError(f"时间格式错误：{value!r}")
    whole, _, fraction = value.partition(".")
    parts = [int(part) for part in whole.split(":")]
    if any(part >= 60 for part in parts[1:]):
        raise ValueError(f"时间分量超出范围：{value}")
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds * 1000 + int(fraction.ljust(3, "0"))


def format_time_ms(total_ms: int, separator: str = ".") -> str:
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{ms:03d}"


def srt_ms(value: str) -> int:
    hh, mm, ss, ms = map(int, re.split(r"[:,]", value))
    return ((hh * 60 + mm) * 60 + ss) * 1000 + ms


def srt_seconds(value: str) -> float:
    return srt_ms(value) / 1000.0


def srt_to_ass(value: str) -> str:
    return format_ass_time(srt_ms(value))


def format_ass_time(total_ms: int) -> str:
    total_cs = (total_ms + 5) // 10
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    seconds, cs = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{cs:02d}"
