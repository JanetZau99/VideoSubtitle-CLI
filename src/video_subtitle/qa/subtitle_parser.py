"""读取 ASS / SRT，保留原文和行号，按时间进行双向唯一匹配。"""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path

from .models import SubtitleDocument, SubtitleEvent, SubtitleGroup

ASS_FIELDS = "layer,start,end,style,name,marginl,marginr,marginv,effect,text".split(",")
TAG = re.compile(r"(?<!\\)\{[^{}]*\}")
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]")
LATIN = re.compile("[a-zA-Z]")
SRT_TAG = re.compile(r"</?(?:i|b|u|s|font)(?:\s[^>]*)?>", re.I)


def timestamp_ms(value: str, fmt: str) -> int:
    """逐位解析时间，负号留给 TIME_001。"""
    fraction = r"\.(\d{2})" if fmt == "ASS" else r",(\d{3})"
    match = re.fullmatch(r"(-?)(\d{1,9}):([0-5]\d):([0-5]\d)" + fraction, value.strip())
    if not match:
        raise ValueError(f"{fmt} 时间格式错误 {value!r}")
    sign, h, m, s, frac = match.groups()
    ms = ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0"))
    return -ms if sign else ms


def plain_ass(raw: str, wrap: str) -> str:
    """隐藏覆盖标签、注释和绘图指令。软换行仅在 WrapStyle=2 下强制换行。"""
    parts = []
    pos = 0
    drawing = False
    for tag in TAG.finditer(raw):
        if not drawing:
            parts.append(raw[pos:tag.start()])
        for setting, number in re.findall(r"\\([pq])(\d+)", tag.group()):
            if setting == "p":
                drawing = bool(number.strip("0"))
            else:
                wrap = number
        if r"\r" in tag.group():
            drawing = False
        pos = tag.end()
    if not drawing:
        parts.append(raw[pos:])
    return ("".join(parts).replace(r"\N", "\n").replace(r"\n", "\n" if wrap == "2" else " ")
            .replace(r"\h", " ").replace(r"\{", "{").replace(r"\}", "}"))


def _fields(names: list[str], value: str) -> dict[str, str]:
    """从两端分隔固定列，即使 Text 不在末尾也保留其中的逗号。"""
    if not names or "" in names or len(names) != len(set(names)):
        raise ValueError("Format 缺失、重复或为空")
    if "text" in names:
        index = names.index("text")
        cols = value.split(",", index)
        tail = cols.pop()
        cols.extend(tail.rsplit(",", len(names) - index - 1))
    else:
        cols = value.split(",")
    if len(cols) != len(names):
        raise ValueError(f"应有 {len(names)} 列，实际 {len(cols)} 列")
    return {k: v if k == "text" else v.strip() for k, v in zip(names, cols)}


def _ass(doc: SubtitleDocument, lines: list[str]) -> None:
    """坏行记入报告，后面的 Dialogue 仍可检查。"""
    section = ""
    sections = set()
    names = []
    for number, line in enumerate(lines, 1):
        clean = line.strip()
        if not clean or clean.startswith(";"):
            continue
        if clean.startswith("[") and clean.endswith("]"):
            section = clean[1:-1].strip().lower()
            sections.add(section)
            names = []
            continue
        key, sep, value = line.partition(":")
        key = key.strip().lower()
        if section == "script info" and sep:
            doc.info[key] = value.strip()
            continue
        if section not in ("events", "v4+ styles", "v4 styles"):
            continue
        if key == "format":
            names = [s.strip().lower() for s in value.split(",")]
            continue
        if key == "comment":
            continue
        try:
            if section != "events" and key == "style":
                row = _fields(names, value)
                if not row.get("name"):
                    raise ValueError("样式缺少 Name")
                doc.styles[row["name"].casefold()] = row
            elif section == "events" and key == "dialogue":
                doc.total_events += 1
                if not names:
                    doc.problems.append(("PARSE_003", number, "缺少 Events Format，尝试标准列顺序", line))
                    names = ASS_FIELDS
                row = _fields(names, value)
                raw = row["text"]
                event = SubtitleEvent(
                    doc.total_events, number, timestamp_ms(row["start"], "ASS"),
                    timestamp_ms(row["end"], "ASS"), row.get("style", "Default"), "", raw,
                    plain_ass(raw, doc.info.get("wrapstyle", "0")), row.get("name", row.get("actor", "")),
                    int(row.get("layer") or 0),
                    {k: int(row.get(k) or 0) for k in ("marginl", "marginr", "marginv")})
                doc.events.append(event)
                if "style" not in row or not event.style:
                    doc.problems.append(("PARSE_001", number, "Dialogue 缺少 Style", line))
                if re.search(r"(?<!\\)[{}]", TAG.sub("", raw)):
                    doc.problems.append(("PARSE_004", number, "疑似不完整的 ASS 标签", raw))
            elif section == "events" and clean.lower().startswith("dialogue"):
                raise ValueError("Dialogue 行缺少正确的分隔符")
        except (ValueError, KeyError) as exc:
            doc.problems.append(("PARSE_001", number, f"ASS 字段错误 {exc}", line))
    for required in ("script info", "v4+ styles", "events"):
        if required not in sections:
            doc.problems.append(("PARSE_003", 0, f"缺少 [{required}]", required))


def _srt(doc: SubtitleDocument, lines: list[str]) -> None:
    """以空行划块，序号可选。定位用时间行的真实行号。"""
    index = 0
    while index < len(lines):
        if not lines[index].strip(" \t"):
            index += 1
            continue
        first = index
        while index < len(lines) and lines[index].strip(" \t"):
            # 块间漏空行时，从下一个时间行恢复，避免其余字幕被吞入上一条。
            if index > first and re.match(r"\s*-?\d+:\d\d:\d\d,\d{3}\s*-->", lines[index]):
                if index == first + 1 and lines[first].strip().isdigit():
                    index += 1
                    continue
                if index > first + 1 and lines[index - 1].strip().isdigit():
                    index -= 1
                doc.problems.append(("PARSE_001", index + 1, "SRT 字幕块之间缺少空行", lines[index]))
                break
            index += 1
        block = lines[first:index]
        doc.total_events += 1
        if block[0].strip().isdigit() and len(block) > 1:
            block = block[1:]
            first += 1
        try:
            start, end = block[0].split("-->")
            end = end.strip().split(maxsplit=1)[0] if end.strip() else ""
            raw = "\n".join(block[1:])
            doc.events.append(SubtitleEvent(
                doc.total_events, first + 1, timestamp_ms(start, "SRT"), timestamp_ms(end, "SRT"),
                "", "", raw, SRT_TAG.sub("", raw)))
        except ValueError as exc:
            doc.problems.append(("PARSE_001", first + 1, f"SRT 时间行错误 {exc}", "\n".join(block)))


def _line_kind(line: str) -> str:
    """数字、货币或单位独占一行时，不把 km/h 等缩写当作英文句子。"""
    if HAN.search(line):
        return "target"
    if re.fullmatch(r"[\s$€¥£+−.,%\d-]+(?:kg|mg|g|km/h|mph|m/s|km|ml|cm|mm|kcal)?[.!?。]?", line, re.I):
        return "unknown"
    return "source" if LATIN.search(line) else "unknown"


def _line_languages(lines: list[str], event: SubtitleEvent) -> list[str]:
    """对称分行时沿用同一半内的语言，无法判断边界时保留疑点。"""
    kinds = [_line_kind(line) for line in lines]
    if "unknown" not in kinds:
        return kinds
    half = len(kinds) // 2
    if len(kinds) % 2 == 0:
        left = set(kinds[:half]) - {"unknown"}
        right = set(kinds[half:]) - {"unknown"}
        if len(left) == len(right) == 1 and left != right:
            return list(left) * half + list(right) * half
    known = set(kinds) - {"unknown"}
    if len(known) == 1:
        event.uncertain = True
        return [next(iter(known))] * len(kinds)
    return kinds


def _inline_roles(event: SubtitleEvent, roles: dict[str, str]) -> bool:
    r"""识别 CLI 生成的 {\rSource}…\N{\rTarget}…，保留真实样式引用。"""
    raw = event.raw_text.split(r"\N")
    parts = event.plain_text.split("\n")
    if len(raw) not in (1, 2) or len(raw) != len(parts):
        return False
    names = []
    for line in raw:
        reset = re.match(r"^\{\\r([^{}\\]+)\}", line)
        if not reset or reset[1].casefold() not in roles:
            return False
        names.append(reset[1].casefold())
    labels = [roles[name] for name in names]
    if len(set(labels)) != len(labels):
        return False
    event.inline_roles = tuple(labels)
    event.language = labels[0] if len(labels) == 1 else "bilingual"
    event.reversed_lines = labels == ["target", "source"]
    for role, part in zip(labels, parts):
        if role == "source":
            event.source = part
        else:
            event.target = part
    return True


def _classify(event: SubtitleEvent, cfg: dict, mode: str) -> None:
    """先识别同一事件内成块的双语，再按样式或文字判断单语。"""
    roles = {cfg["source_style"].casefold(): "source", cfg["target_style"].casefold(): "target"}
    if event.style and _inline_roles(event, roles):
        return
    role = roles.get(event.style.casefold())
    lines = [s for s in event.plain_text.split("\n") if s.strip()]
    kinds = _line_languages(lines, event)
    runs = [k for i, k in enumerate(kinds) if not i or k != kinds[i - 1]]
    if len(runs) == 2 and set(runs) == {"source", "target"}:
        event.language = "bilingual"
        event.reversed_lines = kinds[0] == "target"
        event.source = "\n".join(s for s, k in zip(lines, kinds) if k == "source")
        event.target = "\n".join(s for s, k in zip(lines, kinds) if k == "target")
        return
    if len(runs) > 1:
        event.uncertain = True
    if role:
        event.language = role
    elif mode in ("source", "target"):
        event.language = mode
    elif len(runs) == 1:
        event.language = runs[0]
        if event.language == "target" and re.search(r"[A-Za-z]+(?: +[A-Za-z]+){2,}", event.plain_text):
            event.uncertain = True
    else:
        event.language = "unknown"
    if event.language == "source":
        event.source = event.plain_text
    elif event.language == "target":
        event.target = event.plain_text
    else:
        event.uncertain = True


def parse_file(path: str | Path, cfg: dict, mode: str = "auto") -> SubtitleDocument:
    """严格解码 UTF-8。仅归一化行尾，保留其他控制字符供检查。"""
    path = Path(path)
    fmt = path.suffix[1:].upper()
    if fmt not in ("SRT", "ASS"):
        raise ValueError(f"仅支持 ASS / SRT 文件，收到 {path}")
    data = path.read_bytes()
    encoding = "UTF-8 BOM" if data.startswith(b"\xef\xbb\xbf") else "UTF-8"
    doc = SubtitleDocument(fmt, encoding)
    lines = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    (_ass if fmt == "ASS" else _srt)(doc, lines)
    for event in doc.events:
        _classify(event, cfg, mode)
    if not doc.events:
        doc.problems.append(("PARSE_003", 0, "找不到可解析的字幕事件", ""))
    return doc


def resolve_mode(events: list[SubtitleEvent], mode: str) -> str:
    """单语文件不推断整轨缺失。如已知应有双语，调用者应明确指定。"""
    if mode not in ("auto", "source", "target", "bilingual"):
        raise ValueError(f"未知检查模式 {mode}")
    if mode != "auto":
        return mode
    langs = {e.language for e in events} - {"unknown"}
    if "bilingual" in langs or len(langs) == 2:
        return "bilingual"
    return next(iter(langs), "unknown")


def _match(events: list[SubtitleEvent], tolerance: int) -> tuple[dict[int, int], set[int]]:
    """精确匹配先占位。每轮两端都只有一个候选才配对，歧义双方均保留。"""
    pairs: dict[int, int] = {}
    ambiguous: set[int] = set()
    for window in sorted({0, tolerance}):
        pending = [e for e in events if e.event_id not in pairs and e.event_id not in ambiguous]
        targets = sorted((e for e in pending if e.language == "target"), key=lambda e: e.start_ms)
        starts = [e.start_ms for e in targets]
        choices: dict[int, list[int]] = defaultdict(list)
        for src in pending:
            if src.language != "source":
                continue
            left = bisect_left(starts, src.start_ms - window)
            right = bisect_right(starts, src.start_ms + window)
            for dst in targets[left:right]:
                if abs(src.end_ms - dst.end_ms) <= window:
                    choices[src.event_id].append(dst.event_id)
                    choices[dst.event_id].append(src.event_id)
        for key, candidates in choices.items():
            if len(candidates) == 1 and len(choices[candidates[0]]) == 1:
                pairs[key] = candidates[0]
            else:
                ambiguous.add(key)
    return pairs, ambiguous


def group_events(events: list[SubtitleEvent], mode: str, tolerance: int) -> list[SubtitleGroup]:
    """组时间取两条事件的外包区间。原事件时间不变，供逐轨检查使用。"""
    pairs, ambiguous = _match(events, tolerance) if mode == "bilingual" else ({}, set())
    by_id = {e.event_id: e for e in events}
    groups = []
    used = set()
    for event in events:
        if event.event_id in used:
            continue
        members = [event]
        if event.event_id in pairs:
            members.append(by_id[pairs[event.event_id]])
        used.update(e.event_id for e in members)
        src = next((e for e in members if e.language in ("source", "bilingual")), None)
        dst = next((e for e in members if e.language in ("target", "bilingual")), None)
        groups.append(SubtitleGroup(
            len(groups) + 1, min(e.start_ms for e in members), max(e.end_ms for e in members),
            src.source if src else "", dst.target if dst else "", src, dst,
            ambiguous=event.event_id in ambiguous, unknown_event=event if not (src or dst) else None))
    return groups
