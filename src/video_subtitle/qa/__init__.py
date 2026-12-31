"""bilingual-subtitle V1.1 只读质检接口。"""
from __future__ import annotations

from pathlib import Path

from .models import ValidationReport
from .qa_config import load_config
from .subtitle_parser import parse_file
from .subtitle_rules import validate_document


def validate_path(path: Path, cfg: dict, mode: str) -> ValidationReport:
    """复用已校验的配置，避免每个文件重新加载 JSON。"""
    doc = parse_file(path, cfg, mode)
    return validate_document(doc, path.name, cfg, mode)


def validate_file(input_path: str | Path, config_path: str | Path | None = None,
                  mode: str = "auto", **overrides: object) -> ValidationReport:
    """只读检查一个文件。配置、路径和解码错误交由调用者处理，不退出进程。"""
    return validate_path(Path(input_path), load_config(config_path, **overrides), mode)
