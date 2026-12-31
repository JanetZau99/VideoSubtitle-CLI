"""在内存中检查解析结果。这里不负责读写任何文件。"""
from __future__ import annotations

import re
from collections import Counter
from statistics import mean

from .ass_rules import check_ass
from .check_context import Checks
from .models import SubtitleDocument, SubtitleEvent, SubtitleGroup, ValidationReport
from .number_rules import number_issues
from .subtitle_parser import HAN, LATIN, group_events, resolve_mode

CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ufffd\ufeff\u200b\u202a-\u202e]")
SEMANTICS = {"SEM_001": "否定", "SEM_002": "不确定性", "SEM_003": "程度或范围", "SEM_004": "相关性"}
NUMBERS = {"NUM_001": "疑似数字缺失", "NUM_002": "疑似数字增加", "NUM_003": "数值可能不一致",
           "NUM_004": "单位可能不一致", "NUM_005": "数字可能移至相邻组"}


def _pair(c: Checks, g: SubtitleGroup) -> None:
    """未配对、歧义和时间差分开记录，不把歧义当成缺译。"""
    src, dst = g.source_event, g.target_event
    if g.ambiguous:
        c.add("PAIR_005", "候选配对不唯一", g.events[0].event_id, "双向唯一",
              "按说话人和语境核对候选，未自动配对。", g)
    elif not g.unknown_event:
        if not CONTROL.sub("", g.source_text).strip():
            c.add("PAIR_001", "缺少英文字幕", "", "英文", "核查英文轨、样式及起止时间。", g, src)
        if not CONTROL.sub("", g.target_text).strip():
            c.add("PAIR_002", "缺少中文字幕", "", "中文", "核查中文轨、样式及起止时间。", g, dst)
    if src and dst:
        for code, label, delta in (("PAIR_003", "开始", dst.start_ms - src.start_ms),
                                   ("PAIR_004", "结束", dst.end_ms - src.end_ms)):
            if delta:
                c.add(code, f"中文{label}时间相对英文偏移 {delta:+d} ms", delta, 0,
                      "对照音频复核两轨时间。", g, dst)
    for e in g.events:
        if e.inline_roles:
            wrong_en = HAN.search(e.source)
            wrong_zh = not HAN.search(e.target) and LATIN.search(e.target)
        else:
            if e.language == "bilingual":
                continue
            wrong_en = e.style.casefold() == c.cfg["source_style"].casefold() and HAN.search(e.plain_text)
            wrong_zh = (e.style.casefold() == c.cfg["target_style"].casefold()
                        and not HAN.search(e.plain_text) and LATIN.search(e.plain_text))
        if wrong_en or wrong_zh:
            c.add("PAIR_006", "疑似样式与语言不符", e.style, e.language, "核查专名及轨道分配。", g, e)


def _conflict(a: SubtitleGroup, b: SubtitleGroup) -> int:
    """只比较不同组、相同层且说话人没有明确区别的实际事件。"""
    overlap = 0
    for x in a.events:
        for y in b.events:
            if x.layer != y.layer or (x.speaker and y.speaker and x.speaker != y.speaker):
                continue
            if (a.ambiguous or b.ambiguous) and {x.language, y.language} == {"source", "target"}:
                continue
            overlap = max(overlap, min(x.end_ms, y.end_ms) - max(x.start_ms, y.start_ms))
    return overlap


def _coverage(events: list[SubtitleEvent]) -> int:
    """按原始有效事件求区间并集，排除负时间、空隙和重叠部分。"""
    covered = end = 0
    for e in sorted(events, key=lambda item: item.start_ms):
        if e.end_ms > e.start_ms:
            covered += max(0, e.end_ms - max(end, e.start_ms))
            end = max(end, e.end_ms)
    return covered


def _timeline(c: Checks, ordered: list[SubtitleGroup]) -> None:
    """扫描所有仍在显示的组，发现嵌套重叠并计算空白间隔。"""
    active: list[SubtitleGroup] = []
    last_end = None
    previous = None
    for g in ordered:
        content = (g.source_text, g.target_text)
        if any(content) and content == previous:
            c.add("TEXT_004", "连续字幕完全相同", content, "确认原声重复", "复核是否为有意重复。", g)
        previous = content
        # 相同起止时间的两轨只检查一次，近似配对则检查各自原始时间。
        seen = set()
        for e in g.events:
            if (e.start_ms, e.end_ms) in seen:
                continue
            seen.add((e.start_ms, e.end_ms))
            duration = e.end_ms - e.start_ms
            if e.start_ms < 0:
                c.add("TIME_001", "起始时间为负", e.start_ms, ">= 0 ms", "复核时间轴原点。", g, e)
            if duration <= 0:
                c.add("TIME_002", "结束时间未晚于开始", duration, "> 0 ms", "核查起止时间。", g, e)
                c.skip("非正时长事件未计算 CPS")
            elif duration < c.cfg["min_duration_ms"]:
                c.add("TIME_004", "字幕过短", duration, c.cfg["min_duration_ms"], "结合停顿考虑合并或延长。", g, e)
            elif duration > c.cfg["max_duration_ms"]:
                c.add("TIME_005", "字幕过长", duration, c.cfg["max_duration_ms"], "按语义和发音断句。", g, e)
        if g.duration_ms <= 0:
            continue
        active = [other for other in active if other.end_ms > g.start_ms]
        for other in active:
            overlap = _conflict(other, g)
            if overlap:
                c.add("TIME_003", f"与第 {other.group_id} 组重叠", overlap, "0 ms",
                      "核查同屏对话、图层和剪辑边界。", g)
        active.append(g)
        if last_end is not None and g.start_ms - last_end > c.cfg["max_gap_ms"]:
            c.add("TIME_007", "较长无字幕间隔", g.start_ms - last_end, c.cfg["max_gap_ms"],
                  "对照原声核查停顿，不能据此认定漏译。", g)
        last_end = max(last_end or 0, g.end_ms)


def _text(c: Checks, g: SubtitleGroup, speeds: dict[str, list[float]]) -> None:
    """按可见行检查长度，按原事件时长分别统计中英文阅读速度。"""
    for e in g.events:
        if e.uncertain:
            c.add("PARSE_002", "语言或分行结构不确定", e.raw_text, "可判断的语言分块",
                  "按原文、样式或显式模式复核。", g, e)
        if not CONTROL.sub("", e.plain_text).strip():
            c.add("TEXT_001", "空白字幕", e.raw_text, "可见文字", "核对原声和字幕内容。", g, e)
        placeholders = [s for s in c.cfg["placeholders"] if s.casefold() in e.plain_text.casefold()]
        if placeholders:
            c.add("TEXT_006", "疑似残留占位符", placeholders, "无占位符", "回看校对记录。", g, e)
        chars = CONTROL.findall(e.raw_text)
        if chars:
            c.add("TEXT_007", "异常控制字符或替换字符", [f"U+{ord(ch):04X}" for ch in chars],
                  "正常可见字符", "检查编码和原文。", g, e)
    for lang, text, event in (("english", g.source_text, g.source_event),
                              ("chinese", g.target_text, g.target_event)):
        if not event or not text.strip():
            continue
        zh = lang == "chinese"
        lines = CONTROL.sub("", text).split("\n")
        counts = [len("".join(s.split())) if zh else len(s.expandtabs(1).strip()) for s in lines]
        limit = c.cfg[f"max_{lang}_line_length"]
        for i, length in enumerate(counts, 1):
            if length > limit:
                c.add("TEXT_002" if zh else "TEXT_003", f"{'中文' if zh else '英文'}第 {i} 行过长",
                      length, limit, "复核实际宽度，按语义换行。", g, event)
        duration = event.end_ms - event.start_ms
        if duration <= 0:
            continue
        cps = sum(counts) * 1000 / duration
        speeds[lang].append(cps)
        high = cps > c.cfg[lang + "_cps_high"]
        threshold = c.cfg[lang + ("_cps_high" if high else "_cps_warning")]
        if cps > threshold:
            code = ("CPS_002" if high else "CPS_001") if zh else ("CPS_004" if high else "CPS_003")
            c.add(code, ("高优先级 " if high else "") + ("中文" if zh else "英文") + "阅读速度偏高",
                  round(cps, 3), threshold, "结合实际语速、停顿和断句复核。", g, event)

    words = re.findall(r"[A-Za-z]+", g.target_text)
    if (not HAN.search(g.target_text) and len(words) >= 4 and sum(w.islower() for w in words) >= 2):
        c.add("TEXT_005", "译文疑似保留英文句子", g.target_text, "中文译文或有意保留的原文",
              "排除术语、专名、引用和缩写。", g, g.target_event)


def _semantic(c: Checks, group: SubtitleGroup) -> None:
    """词表只提出复核线索，不对准确性下结论。"""
    source = " ".join(group.source_text.lower().split())
    for code, label in SEMANTICS.items():
        terms = c.cfg["semantic_terms"][code]
        if any(word in group.target_text for word in terms["zh"]):
            continue
        for word in terms["en"]:
            prefix = "" if word in ("n't", "n’t") else r"(?<![a-z])"
            if re.search(prefix + re.escape(word.lower()) + r"(?![a-z])", source):
                c.add(code, f"疑似遗漏{label}表达 {word}", word, terms["zh"],
                      "结合上下文复核语气、范围和因果关系，允许其他译法。", group)
                break


def _average(values: list) -> float | None:
    return round(mean(values), 3) if values else None


def validate_document(doc: SubtitleDocument, file_name: str, cfg: dict, mode: str = "auto") -> ValidationReport:
    """建立分组、分派检查并计算报告统计。输入文档保持不变。"""
    mode = resolve_mode(doc.events, mode)
    groups = group_events(doc.events, mode, cfg["pairing_tolerance_ms"])
    report = ValidationReport(file_name, doc.file_format, doc.encoding, doc.total_events, len(groups), 0)
    c = Checks(cfg, report, mode)
    c.skip("音画同步、实际渲染、事实核查与完整语义审校需另行执行")
    for code, line, message, raw in doc.problems:
        c.add(code, message, raw, "有效字幕格式", "核对原文件对应行或区段。", line=line)
    if doc.total_events > len(doc.events) or not groups:
        c.skip("无法解析的条目未执行时间、配对、文本及语义检查")
    if mode != "bilingual":
        c.skip(f"{mode} 模式未执行 PAIR、NUM、SEM")
    if any(g.unknown_event for g in groups):
        c.skip("未知语言事件未计算分语言行长、CPS 或推断缺轨")
    if not any(g.target_event for g in groups):
        c.skip("没有可识别中文轨，未执行中文行长、中文 CPS 和 TEXT_005")
    if not any(g.source_event for g in groups):
        c.skip("没有可识别英文轨，未执行英文行长和英文 CPS")
    if doc.file_format == "ASS":
        check_ass(c, doc, groups)
    else:
        c.skip("SRT 不执行 ASS 样式规则 STYLE")
    speeds: dict[str, list[float]] = {"chinese": [], "english": []}
    ordered = sorted(groups, key=lambda g: (g.start_ms, g.group_id))
    _timeline(c, ordered)
    report.total_duration_ms = _coverage(doc.events)
    previous: SubtitleEvent | None = None
    by_event = {e.event_id: g for g in groups for e in g.events}
    for e in doc.events:
        g = by_event[e.event_id]
        if previous and previous.start_ms > e.start_ms and by_event[previous.event_id] is not g:
            c.add("TIME_006", "文件中起始时间倒序", e.start_ms, previous.start_ms,
                  "核对原始事件顺序。", g, e)
        previous = e
    complete = sum(bool(CONTROL.sub("", g.source_text).strip() and CONTROL.sub("", g.target_text).strip())
                   for g in groups)
    for g in groups:
        _text(c, g, speeds)
        if mode == "bilingual":
            _pair(c, g)
            if g.source_text.strip() and g.target_text.strip():
                _semantic(c, g)
    if mode == "bilingual":
        if complete < len(groups):
            c.skip("未配对或空白组未执行双语数字和语义对照")
        for g, code, actual, expected in number_issues(ordered):
            c.add(code, NUMBERS[code], actual, expected,
                  "核对前后组、数值范围、单位换算及重新断句。", g)
    levels = Counter(i.severity for i in report.issues)
    report.error_count, report.warning_count, report.info_count = (levels[k] for k in ("ERROR", "WARNING", "INFO"))
    hits = Counter(i.rule_id for i in report.issues)
    durations = [g.duration_ms for g in groups if g.duration_ms > 0]
    report.statistics = {
        "mode": mode, "parsed_events": len(doc.events), "bilingual_groups": complete,
        "source_count": sum(g.source_event is not None for g in groups),
        "target_count": sum(g.target_event is not None for g in groups),
        "unpaired_count": len(groups) - complete if mode == "bilingual" else None,
        "ambiguous_events": sum(g.ambiguous for g in groups),
        "average_duration_ms": _average(durations), "min_duration_ms": min(durations, default=None),
        "max_duration_ms": max(durations, default=None),
        "average_chinese_cps": _average(speeds["chinese"]), "average_english_cps": _average(speeds["english"]),
        "short_count": hits["TIME_004"], "long_count": hits["TIME_005"], "empty_count": hits["TEXT_001"],
        "timeline_issue_count": sum(hits[k] for k in ("TIME_001", "TIME_002", "TIME_003", "TIME_006")),
        "style_issue_count": sum(n for k, n in hits.items() if k.startswith("STYLE_")),
        "rule_hits": dict(sorted(hits.items()))}
    return report
