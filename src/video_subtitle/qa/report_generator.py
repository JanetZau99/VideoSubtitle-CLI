"""将同一份结果输出成控制台摘要、Excel 友好的 CSV 和结构化 JSON。"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path

from .models import ValidationReport

COLUMNS = ("rule_id", "severity", "group_id", "line_number", "start_time", "end_time",
           "duration", "source_text", "target_text", "actual_value", "expected_value",
           "message", "suggestion")


def timecode(ms: int | None) -> str:
    """使用可读的毫秒时间码，保留负号。"""
    if ms is None:
        return ""
    hours, rest = divmod(abs(ms), 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, fraction = divmod(rest, 1000)
    sign = "-" if ms < 0 else ""
    return f"{sign}{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}"


def report_dict(report: ValidationReport) -> dict:
    """JSON 中保留原始问题值，不加 Excel 防护字符。"""
    data = asdict(report)
    return {
        "metadata": {key: data[key] for key in ("file_name", "file_format", "encoding")},
        "summary": {key: data[key] for key in ("total_events", "total_groups", "total_duration_ms",
                                              "error_count", "warning_count", "info_count")},
        "statistics": data["statistics"], "issues": data["issues"], "skipped_checks": data["skipped_checks"],
    }


def _cell(value: object) -> object:
    """CSV 引号不能阻止公式执行，危险文本额外加单引号。"""
    if isinstance(value, (list, dict, tuple)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        probe = value.lstrip(" \t\r\n\v\f\ufeff\u200b\u00a0\u3000").lstrip()
        if probe.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
    return value


def write_reports(report: ValidationReport, directory: Path, fmt: str = "all",
                  base: str | None = None) -> list[Path]:
    """只写报告。通过临时文件替换旧报告，避免写穿符号链接或硬链接。"""
    from tempfile import NamedTemporaryFile

    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    stem = base or Path(report.file_name).stem
    # 分次检查不同目录下的同名 ASS / SRT 时，也不能覆盖另一格式的报告。
    existing = directory / f"{stem}_qa.json"
    if existing.is_file():
        try:
            prior = json.loads(existing.read_text(encoding="utf-8-sig"))
            same = prior["metadata"]["file_name"] == report.file_name
        except (KeyError, TypeError, ValueError):
            same = False
        if not same:
            stem = report.file_name
    elif (directory / f"{stem}_qa.csv").exists():
        # 只有 CSV 时没有文件元数据可供核实。
        stem = report.file_name
    for ext in ("csv", "json") if fmt == "all" else (fmt,):
        if ext not in ("csv", "json"):
            raise ValueError(f"未知报告格式 {ext}")
        path = directory / f"{stem}_qa.{ext}"
        encoding = "utf-8-sig" if ext == "csv" else "utf-8"
        temp = NamedTemporaryFile("w", encoding=encoding, newline="", dir=directory, delete=False)
        try:
            with temp as out:
                if ext == "json":
                    json.dump(report_dict(report), out, ensure_ascii=False, indent=2, allow_nan=False)
                    out.write("\n")
                else:
                    writer = csv.writer(out)
                    writer.writerow(COLUMNS)
                    for issue in report.issues:
                        row = asdict(issue)
                        row["start_time"] = timecode(issue.start_ms)
                        row["end_time"] = timecode(issue.end_ms)
                        row["duration"] = timecode(issue.end_ms - issue.start_ms) if issue.start_ms is not None else ""
                        writer.writerow([_cell(row[k]) for k in COLUMNS])
            Path(temp.name).replace(path)
        finally:
            Path(temp.name).unlink(missing_ok=True)
        paths.append(path)
    return paths


def summary(report: ValidationReport, paths: list[Path]) -> str:
    """空统计用横线表示，避免混同于零。"""
    r, s = report, report.statistics
    avg = [s["average_" + k] for k in ("duration_ms", "chinese_cps", "english_cps")]
    duration, zh, en = ["—" if v is None else v for v in avg]
    hits = "  ".join(f"{k} × {v}" for k, v in s["rule_hits"].items())
    return "\n".join([
        f"{r.file_name}  |  {r.file_format}  |  {r.encoding}  |  {s['mode']}",
        f"字幕覆盖 {timecode(r.total_duration_ms)}  原始事件 {r.total_events}  "
        f"字幕组 {r.total_groups}  完整双语组 {s['bilingual_groups']}",
        f"平均时长 {duration} ms  平均中文 CPS {zh}  平均英文 CPS {en}",
        f"ERROR {r.error_count}  WARNING {r.warning_count}  INFO {r.info_count}",
        "命中规则  " + (hits or "无"), "未执行  " + "；".join(r.skipped_checks),
        *[f"报告  {path.absolute()}" for path in paths]])
