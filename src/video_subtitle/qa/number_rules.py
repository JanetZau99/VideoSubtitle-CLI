"""数字仅用于提示复核。用 Decimal 比较，保留原始单位和数值供人判断。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterator

from .models import SubtitleGroup

UNITS = {
    "kg": "公斤 千克 kg kilograms kilogram", "mg": "毫克 mg milligrams milligram",
    "g": "克 g grams gram", "μg": "微克 μg mcg", "ml": "毫升 ml", "l": "升 l liters liter",
    "km/h": "km/h kph 公里/小时 千米/小时", "m/s": "m/s 米/秒", "mph": "mph 英里/小时",
    "km": "千米 公里 km", "cm": "厘米 cm", "mm": "毫米 mm", "m": "米 m meters meter",
    "s": "秒 seconds second sec s", "min": "分钟 minutes minute min",
    "h": "小时 hours hour hr h", "day": "天 days day", "year": "年 years year",
    "kcal": "千卡 大卡 kcal", "lb": "磅 pounds pound lb lbs", "°c": "摄氏度 °c",
}
ALIASES = {alias: unit for unit, words in UNITS.items() for alias in words.split()}
UNIT = "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True)))
DIGITS = "零一二三四五六七八九"
CN = r"[零〇一二两三四五六七八九十百千万]+(?:点[零一二三四五六七八九]+)?"
ARABIC = r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
TOKEN = re.compile(
    rf"(?P<prefix>百分之)?(?P<sign>[+负正-]?)(?P<num>{ARABIC}|(?(prefix){CN}|{CN}(?=\s*(?:{UNIT}|%))))"
    rf"(?:\s*(?P<unit>%|(?:{UNIT})(?![a-z])))?", re.I)


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    label: str


def _decimal(raw: str) -> Decimal:
    """支持阿拉伯数字及常见中文位值、逐字年份和小数。"""
    if raw[0] == "." or raw[0].isdecimal():
        return Decimal(raw.replace(",", ""))
    whole, _, frac = raw.replace("两", "二").replace("〇", "零").partition("点")
    digits = str.maketrans(DIGITS, "0123456789")
    if whole.translate(digits).isdigit():
        number = whole.translate(digits)
    else:
        high = part = digit = 0
        for ch in whole:
            if ch in DIGITS:
                digit = DIGITS.index(ch)
            elif ch == "万":
                high += (part + digit or 1) * 10000
                part = digit = 0
            else:
                part += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
                digit = 0
        number = high + part + digit
    return Decimal(f"{number}.{frac.translate(digits) or '0'}")


def quantities(text: str) -> list[Quantity]:
    """把区间分隔符与负号区分开，范围的两个端点各检查一次。"""
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    # 紧贴数字或两侧都有空格的短横线按区间处理，保留“0.5 -5”中的负号。
    text = re.sub(r"(?<=\d)(?:-(?=[+-]?\d)|\s+-\s+(?=[+-]?\d))", " ~ ", text)
    text = re.sub(rf"(\d\s*(?:{UNIT}|%))(?:-(?=[+-]?\d)|\s+-\s+(?=[+-]?\d))",
                  r"\1 ~ ", text, flags=re.I)
    values = []
    last = 0
    for match in TOKEN.finditer(text):
        value = _decimal(match["num"])
        if match["sign"] in ("-", "负"):
            value = -value
        unit = (match["unit"] or "").lower()
        unit = "%" if match["prefix"] or unit == "%" else ALIASES.get(unit, "")
        if values and re.fullmatch(r"\s*(?:~|to|至|到|–|—|-)\s*", text[last:match.start()], re.I):
            prev = values[-1]
            if not prev.unit and unit:
                values[-1] = Quantity(prev.value, unit, prev.label)
        values.append(Quantity(value, unit, match.group().strip()))
        last = match.end()
    return values


def _equal(a: Quantity, b: Quantity) -> bool:
    """百分比和无单位比例之间允许等价，年份可省略年字。"""
    if {a.unit, b.unit} == {"%", ""}:
        pct, ratio = (a, b) if a.unit == "%" else (b, a)
        return pct.value / 100 == ratio.value
    if {a.unit, b.unit} == {"year", ""} and 1000 <= a.value <= 9999:
        return a.value == b.value
    return a.unit == b.unit and a.value == b.value


def number_issues(groups: list[SubtitleGroup]) -> Iterator[tuple[SubtitleGroup, str, str, str]]:
    """先消去同组等价项，再一对一查相邻组剩余项，避免重复消费同一个数字。"""
    remaining = []
    for group in groups:
        src, dst = [], []
        if group.source_text.strip() and group.target_text.strip():
            dst = quantities(group.target_text)
            for a in quantities(group.source_text):
                match = next((b for b in dst if _equal(a, b)), None)
                if match:
                    dst.remove(match)
                else:
                    src.append(a)
        remaining.append((src, dst))

    for i, (src, _) in enumerate(remaining):
        for j in (i - 1, i + 1):
            if not 0 <= j < len(groups):
                continue
            nearby = remaining[j][1]
            for a in src.copy():
                match = next((b for b in nearby if _equal(a, b)), None)
                if match:
                    src.remove(a)
                    nearby.remove(match)
                    yield groups[i], "NUM_005", f"第 {groups[j].group_id} 组 {match.label}", a.label

    for group, (src, dst) in zip(groups, remaining):
        # 同值异单位优先，其次比较同单位数值，最后才判断增减。
        for a in src.copy():
            b = next((b for b in dst if b.value == a.value), None)
            if b:
                yield group, "NUM_004", b.label, a.label
                src.remove(a)
                dst.remove(b)
        for a in src:
            if not dst:
                yield group, "NUM_001", "", a.label
                continue
            b = next((b for b in dst if b.unit == a.unit), dst[0])
            dst.remove(b)
            yield group, "NUM_003", b.label, a.label
            if b.unit != a.unit:
                yield group, "NUM_004", b.label, a.label
        for b in dst:
            yield group, "NUM_002", b.label, ""
