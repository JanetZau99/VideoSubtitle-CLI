"""ASS 静态样式核对。真实字形、自动换行和碰撞仍需渲染确认。"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .check_context import Checks
from .models import SubtitleDocument, SubtitleEvent, SubtitleGroup
from .subtitle_parser import TAG


def ass_color(rgb: str) -> str:
    """将 #RRGGBB 转成 ASS 的不透明 &HAABBGGRR。"""
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", rgb):
        raise ValueError(f"颜色格式错误 {rgb}")
    return f"&H00{rgb[5:7]}{rgb[3:5]}{rgb[1:3]}".upper()


def _same(actual: str, expected: object) -> bool:
    if isinstance(expected, str):
        if expected.startswith("&H"):
            value = actual.upper().rstrip("&")
            if not re.fullmatch(r"&H[0-9A-F]{1,8}", value):
                return False
            return value[2:].zfill(8) == expected[2:]
        return actual.casefold() == expected.casefold()
    try:
        return Decimal(actual) == Decimal(str(expected))
    except InvalidOperation:
        return False


def _margin(event: SubtitleEvent, doc: SubtitleDocument) -> int | None:
    """非零事件边距优先于样式，缺值不当成零。"""
    style = doc.styles.get(event.style.casefold(), {})
    try:
        return event.margins.get("marginv") or int(style.get("marginv", ""))
    except ValueError:
        return None


def _position(c: Checks, doc: SubtitleDocument, group: SubtitleGroup) -> None:
    """分开处理同一 Dialogue 内换行与两条独立 Dialogue。"""
    src, dst = group.source_event, group.target_event
    if not src or not dst:
        return
    expected = c.cfg["expected_ass_styles"]
    top, bottom = _margin(src, doc), _margin(dst, doc)
    reason = ""
    if src is dst:
        if src.reversed_lines:
            reason = "同条 Dialogue 中中文在前"
        elif src.inline_roles == ("source", "target"):
            c.skip("行内双语样式的实际排版与换行需渲染复核")
        else:
            reason = "单条双语 Dialogue 需确认分行样式与位置"
    elif top is None or bottom is None:
        reason = "无法确定有效垂直边距"
    elif any(doc.styles.get(e.style.casefold(), {}).get("alignment") != "2" for e in (src, dst)):
        reason = "非底部居中，无法按底部边距判断相对位置"
    elif top - bottom < expected["Target"]["Fontsize"] * (1 + group.target_text.count("\n")):
        reason = "英文可能低于中文或两行距离不足"
    elif "\n" in group.target_text or "\n" in group.source_text:
        reason = "多行字幕需核实实际字高与行距"
    if reason:
        c.add("STYLE_006", reason, [top, bottom], "英文在上，中文在下",
              "渲染复核换行、字体和事件级 MarginV。", group)


def check_ass(c: Checks, doc: SubtitleDocument, groups: list[SubtitleGroup]) -> None:
    """核对画布、样式声明、引用、事件覆盖与 BOM。"""
    spec = c.cfg["expected_ass_styles"]
    for key in ("PlayResX", "PlayResY"):
        value = doc.info.get(key.lower(), "")
        if not _same(value, spec[key]):
            c.add("STYLE_001", f"画布 {key} 偏差", value, spec[key], "核对 Script Info 与视频画布。")
    if spec["require_bom"] and doc.encoding != "UTF-8 BOM":
        c.add("STYLE_007", "ASS 未使用 UTF-8 BOM", doc.encoding, "UTF-8 BOM", "交付副本建议使用 utf-8-sig。")
    # 单条双语排版由同一底部锚点向上换行。单语同样无需预留另一轨高度。
    single_anchor = bool(doc.events) and all(
        e.inline_roles == ("source", "target") or len(e.inline_roles) == 1 for e in doc.events
    )
    for role in ("Source", "Target"):
        name = c.cfg[role.lower() + "_style"]
        style = doc.styles.get(name.casefold())
        if not style:
            c.add("STYLE_002", f"缺少样式 {name}", "", name, "添加样式或指定自定义名称。")
            c.skip(f"{name} 未定义，无法比较该样式参数")
            continue
        for key, expected in spec[role].items():
            if single_anchor and role == "Source" and key == "MarginV":
                expected = spec["Target"]["MarginV"]
            actual = style.get(key.lower(), "")
            if key.endswith("Colour"):
                expected = ass_color(expected)
            if not _same(actual, expected):
                code = "STYLE_005" if key.startswith("Margin") else "STYLE_004"
                c.add(code, f"{name} 的 {key} 偏离配置", actual, expected, "核对样式模板及用户要求。")
    for group in groups:
        for event in group.events:
            if event.style.casefold() not in doc.styles:
                c.add("STYLE_003", "Dialogue 引用了未定义样式", event.style, "已声明的样式",
                      "核对 Style 引用。", group, event)
            role = "Target" if event.language == "target" else "Source"
            for key in ("MarginL", "MarginR", "MarginV"):
                value = event.margins.get(key.lower(), 0)
                # 英文垂直位置可以随中文实际高度动态调整。
                if key == "MarginV" and (role == "Source" or event.language == "bilingual"):
                    continue
                if value and value != spec[role][key]:
                    c.add("STYLE_005", f"事件覆盖 {key}", value, spec[role][key],
                          "确认事件边距是否有意调整。", group, event)
            tags = "".join(TAG.findall(event.raw_text))
            if event.inline_roles:
                # 只排除已识别的行首样式重置，其余定位和字号覆盖仍需报告。
                tags = "".join(TAG.findall(re.sub(r"(^|\\N)\{\\r[^{}\\]+\}", "", event.raw_text)))
            if re.search(r"\\(?:pos|move|org|an\d|a\d|fs|fn|fsc|r|p\d|q\d|t\(|[1-4]?c&|bord|shad)", tags, re.I):
                c.add("STYLE_006", "覆盖标签可能影响排版或样式", tags, "需渲染复核",
                      "核对实际定位、颜色与字体。", group, event)
        _position(c, doc, group)
