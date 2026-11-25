"""Small, dependency-free ASS helpers shared by renderers."""

import re


def ass_color(value: str) -> str:
    value = value.lstrip("#")
    rr, gg, bb = value[0:2], value[2:4], value[4:6]
    return f"&H00{bb}{gg}{rr}".upper()


def ass_escape(value: str) -> str:
    value = re.sub(r"\\+h", " ", value)
    return value.replace("\\", "\\\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def srt_to_ass(value: str) -> str:
    hh, mm, ss, ms = map(int, re.split(r"[:,]", value))
    total_cs = ((hh * 60 + mm) * 60 + ss) * 100 + (ms + 5) // 10
    hours, rem = divmod(total_cs, 360000)
    minutes, rem = divmod(rem, 6000)
    seconds, centiseconds = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centiseconds:02d}"
