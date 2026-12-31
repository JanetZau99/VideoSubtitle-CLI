"""独立质检模式和生成后质检共享同一引擎，无需安装 Skill。"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from . import validate_path
from .qa_config import LIMITS, load_config
from .report_generator import summary, write_reports

OVERRIDES = (*LIMITS, "source_style", "target_style")


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """同一入口支持质检已有文件和配置生成后的自动检查。"""
    group = parser.add_argument_group("Subtitle QA v1.1")
    group.add_argument("--validate", "--qa", type=Path, metavar="ASS_SRT_OR_DIR",
                       help="Read-only ASS/SRT checks, no video, translation or FFmpeg")
    group.add_argument("--qa-config", "--config", type=Path, help="Override QA defaults with JSON")
    group.add_argument("--batch", action="store_true", help="With --validate, scan a directory recursively")
    group.add_argument("--strict", action="store_true", help="Exit 1 on QA warnings or errors")
    group.add_argument("--format", choices=("csv", "json", "all"), default="all", help="QA report formats")
    group.add_argument("--mode", choices=("auto", "bilingual", "source", "target"), default="auto",
                       help="Input language mode for --validate")
    for key in OVERRIDES:
        kind = str if key.endswith("style") else float if "cps" in key else int
        group.add_argument("--" + key.replace("_", "-"), type=kind, default=argparse.SUPPRESS)


def config_from_args(args: argparse.Namespace) -> dict:
    """阈值依次取命令行、用户配置和包内默认值。"""
    return load_config(args.qa_config, **{k: vars(args)[k] for k in OVERRIDES if k in vars(args)})


def check_existing(args: argparse.Namespace, cfg: dict) -> int:
    """批量时隔离文件错误，按 2、1、0 优先级汇总退出码。"""
    root = args.validate.expanduser()
    try:
        if args.batch:
            if not root.is_dir():
                raise ValueError("--batch 需要输入目录")
            files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".srt", ".ass"))
            if not files:
                raise ValueError("目录中未找到 ASS 或 SRT 文件")
        else:
            if not root.is_file():
                raise ValueError("找不到字幕文件，目录检查请加 --batch")
            files = [root]
    except (ValueError, OSError) as exc:
        print(f"无法开始检查 {root}  {exc}", file=sys.stderr)
        return 2

    totals = Counter()
    failures = 0
    for path in files:
        try:
            report = validate_path(path, cfg, args.mode)
            directory = args.output_dir or path.parent
            if args.batch and args.output_dir:
                directory /= path.parent.relative_to(root)
            # 同目录同名 ASS 和 SRT 必须分别保留报告。
            other = ".ass" if path.suffix.lower() == ".srt" else ".srt"
            sibling = path.with_suffix(other)
            base = path.name if sibling.is_file() or path.with_suffix(other.upper()).is_file() else path.stem
            paths = [] if args.dry_run else write_reports(report, directory, args.format, base)
            print(summary(report, paths))
            totals.update(ERROR=report.error_count, WARNING=report.warning_count, INFO=report.info_count)
        except Exception as exc:
            failures += 1
            print(f"检查失败 {path}  {type(exc).__name__}  {exc}", file=sys.stderr)
    if args.batch:
        print(f"共 {len(files)} 个文件  完成 {len(files) - failures}  执行失败 {failures}  "
              f"ERROR {totals['ERROR']}  WARNING {totals['WARNING']}  INFO {totals['INFO']}")
    if failures:
        return 2
    return int(bool(totals["ERROR"] or (args.strict and totals["WARNING"])))


def supported_output(source_lang: str, target_lang: str, mode: str) -> bool:
    """只对实际输出的英源、中文目标应用中英语言规则。"""
    source = source_lang.lower().replace("_", "-").split("-")[0]
    target = target_lang.lower().replace("_", "-").split("-")[0]
    return (mode == "target" or source == "en") and (mode == "source" or target == "zh")


def check_generated(files: tuple[Path, Path], project: Path, cfg: dict, mode: str,
                    fmt: str, artifacts: dict[str, str]) -> dict:
    """复读磁盘产物，按格式分别记录，避免将相同内容的两份报告累加。"""
    results = {}
    directory = project / "review" / "subtitle_qa"
    for path in files:
        report = validate_path(path, cfg, mode)
        key = path.suffix[1:].lower()
        paths = write_reports(report, directory, fmt, base=path.name)
        for output in paths:
            artifacts[f"subtitle_qa_{key}_{output.suffix[1:]}"] = str(output.relative_to(project))
        results[key] = {
            "error_count": report.error_count, "warning_count": report.warning_count,
            "info_count": report.info_count, "skipped_checks": report.skipped_checks,
        }
        print(summary(report, paths))
    return results
