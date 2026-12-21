"""Small, dependency-free ASS helpers shared by renderers."""

from ..time_utils import srt_to_ass
import re


def ass_color(value: str) -> str:
    value = value.lstrip("#")
    rr, gg, bb = value[0:2], value[2:4], value[4:6]
    return f"&H00{bb}{gg}{rr}".upper()


def ass_escape(value: str) -> str:
    value = re.sub(r"\\+h", " ", value)
    return value.replace("\\", "\\\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


