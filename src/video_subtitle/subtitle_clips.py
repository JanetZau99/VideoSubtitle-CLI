"""Slice existing bilingual subtitles without translation or video encoding."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from .io.srt import format_srt, parse_srt
from .models import ClipSpec, Cue
from .time_utils import format_ass_time, format_time_ms, parse_time_ms, srt_ms


def relative_times(start: int, end: int, clip: ClipSpec) -> tuple[int, int] | None:
    """Intersect half-open intervals before moving the origin to the cut."""
    left = max(start, clip.start_ms)
    right = min(end, clip.end_ms)
    if left >= right:
        return None
    return left - clip.start_ms, right - clip.start_ms


@dataclass
class AssEvent:
    start: int
    end: int
    fields: list[str]
    start_col: int
    end_col: int
    prefix: str

    @property
    def is_dialogue(self) -> bool:
        return self.prefix.strip().lower() == "dialogue"


def read_ass(path: Path) -> list[str | AssEvent]:
    """Keep all untimed lines in place, including styles and embedded fonts."""
    rows = []
    in_events = False
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if line.strip().startswith("[") and line.strip().endswith("]"):
            in_events = line.strip().lower() == "[events]"
            count, start_col, end_col = 10, 1, 2
        prefix, _, value = line.partition(":")
        kind = prefix.strip().lower()
        if in_events and kind == "format":
            names = [name.strip().lower() for name in value.split(",")]
            if names[-1] != "text" or "start" not in names or "end" not in names:
                raise ValueError(f"{path.name} 第 {number} 行 ASS 事件格式错误")
            count, start_col, end_col = len(names), names.index("start"), names.index("end")
        if not in_events or kind not in ("dialogue", "comment"):
            rows.append(line)
            continue
        # The last field can contain commas, line breaks (\N) and style overrides.
        fields = value.split(",", count - 1)
        try:
            if len(fields) != count:
                raise ValueError("字段数量不足")
            start = parse_time_ms(fields[start_col])
            end = parse_time_ms(fields[end_col])
            if end < start:
                raise ValueError("结束时间早于开始时间")
        except ValueError as error:
            raise ValueError(f"{path.name} 第 {number} 行 ASS 错误：{error}") from error
        rows.append(AssEvent(start, end, fields, start_col, end_col, prefix))
    if not any(isinstance(row, AssEvent) and row.is_dialogue for row in rows):
        raise ValueError(f"{path.name} 缺少 [Events] 下的 Dialogue 字幕")
    return rows


def slice_ass(rows: list[str | AssEvent], clip: ClipSpec) -> tuple[str, int]:
    lines = []
    count = 0
    # ASS timestamps have centisecond precision. Never extend past the clip.
    limit = clip.duration_ms // 10 * 10
    for row in rows:
        if isinstance(row, str):
            lines.append(row)
            continue
        times = relative_times(row.start, row.end, clip)
        if times is None:
            continue
        start, end = times
        left, right = format_ass_time(start), format_ass_time(min(end, limit))
        if start >= limit or left == right:
            continue
        fields = row.fields.copy()
        fields[row.start_col], fields[row.end_col] = left, right
        lines.append(row.prefix + ":" + ",".join(fields))
        if row.is_dialogue:
            count += 1
    return "\n".join(lines) + "\n", count


def slice_srt(cues: list[tuple[int, int, str]], clip: ClipSpec) -> tuple[str, int]:
    result = []
    for left, right, text in cues:
        times = relative_times(left, right, clip)
        if times:
            start, end = (format_time_ms(ms, ",") for ms in times)
            result.append(Cue(len(result) + 1, start, end, text))
    return format_srt(result), len(result)


def load_subtitles(path: Path) -> Callable[[ClipSpec], tuple[str, int]]:
    """Parse once per batch. Return a renderer accepting one ClipSpec."""
    if not path.is_file():
        raise FileNotFoundError(f"字幕文件不存在：{path}")
    if path.suffix.lower() == ".ass":
        rows = read_ass(path)
        return lambda clip: slice_ass(rows, clip)
    if path.suffix.lower() == ".srt":
        cues = []
        for cue in parse_srt(path, preserve_lines=True):
            start, end = srt_ms(cue.start), srt_ms(cue.end)
            if end < start:
                raise ValueError(f"{path.name} 第 {cue.index} 条字幕结束时间早于开始时间")
            cues.append((start, end, cue.text))
        return lambda clip: slice_srt(cues, clip)
    raise ValueError("字幕切片仅支持 UTF-8 编码的 .ass 或 .srt 文件")


def write_subtitle_clip(source: Path, output: Path, text: str, count: int, *,
                        overwrite: bool, dry_run: bool) -> str:
    if output.is_symlink() or (output.exists() and output.samefile(source)):
        raise ValueError(f"字幕输出路径与源文件冲突或为符号链接：{output}")
    if not count:
        print("      警告：此时间段没有字幕，跳过写入，已有文件保持不变。")
        return "Skipped"
    if output.exists():
        if not output.is_file():
            raise ValueError(f"字幕输出路径不是普通文件：{output}")
        if not overwrite:
            print("      字幕已存在，跳过。如需更新请使用 --overwrite。")
            return "Skipped"
    if dry_run:
        return "Planned"
    # Finish writing before replacing any manually edited subtitles.
    temp = NamedTemporaryFile(mode="w", encoding="utf-8-sig", dir=output.parent, delete=False)
    pending = Path(temp.name)
    try:
        with temp:
            temp.write(text)
        if overwrite:
            pending.replace(output)
        else:
            if output.exists():
                raise FileExistsError(output)
            pending.rename(output)
    finally:
        pending.unlink(missing_ok=True)
    return "Completed"
