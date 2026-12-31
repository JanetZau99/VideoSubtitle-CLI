"""读取项目建议值，逐层合并并检查类型，避免拼写错误被静默忽略。"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("qa-config.json")
LIMITS = ("min_duration_ms", "max_duration_ms", "max_gap_ms", "pairing_tolerance_ms",
          "max_chinese_line_length", "max_english_line_length",
          "chinese_cps_warning", "chinese_cps_high", "english_cps_warning", "english_cps_high")
COUNTS = {"PARSE": 4, "TIME": 7, "PAIR": 6, "TEXT": 7, "CPS": 4, "NUM": 5, "SEM": 4, "STYLE": 7}
RULES = {f"{prefix}_{n:03}" for prefix, count in COUNTS.items() for n in range(1, count + 1)}
ERRORS = {"PARSE_001", "PARSE_003", "TIME_001", "TIME_002", "PAIR_001", "PAIR_002", "TEXT_001"}
INFOS = {"TIME_007", "TEXT_004", "NUM_005"}


def _read(path: Path) -> dict:
    """允许配置文件带 BOM。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取配置 {path}，请检查路径、UTF-8 和 JSON 语法。{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"配置 {path} 顶层应为 JSON 对象")
    return data


def _merge(base: dict, extra: dict, prefix: str = "") -> None:
    """字典按字段合并，列表整体替换。"""
    for key, value in extra.items():
        name = prefix + key
        if key not in base and prefix != "severity_overrides.":
            raise ValueError(f"未知配置项 {name}")
        if isinstance(base.get(key), dict):
            if not isinstance(value, dict):
                raise ValueError(f"{name} 应为对象")
            _merge(base[key], value, name + ".")
        else:
            base[key] = value


def _validate(cfg: dict) -> None:
    """同时检查默认文件和用户覆盖后的最终值。"""
    for key in LIMITS:
        value = cfg[key]
        allowed = (int, float) if "cps" in key else (int,)
        if type(value) not in allowed or not 0 <= value < math.inf:
            raise ValueError(f"{key} 应为非负有限数，毫秒和行长须用整数")
    if cfg["min_duration_ms"] > cfg["max_duration_ms"]:
        raise ValueError("min_duration_ms 不能大于 max_duration_ms")
    for lang in ("chinese", "english"):
        if cfg[lang + "_cps_warning"] > cfg[lang + "_cps_high"]:
            raise ValueError(lang + "_cps_high 低于普通警告阈值")
    for key in ("source_style", "target_style"):
        if not isinstance(cfg[key], str) or not cfg[key].strip() or cfg[key].strip() != cfg[key]:
            raise ValueError(f"{key} 应为非空名称，首尾不留空格")
    names = (cfg["source_style"], cfg["target_style"])
    if names[0].casefold() == names[1].casefold():
        raise ValueError("source_style 和 target_style 应为两个不同的非空名称，首尾不留空格")
    styles = cfg["expected_ass_styles"]
    if type(styles["require_bom"]) is not bool:
        raise ValueError("require_bom 应为布尔值")
    for key in ("PlayResX", "PlayResY"):
        if type(styles[key]) is not int or styles[key] <= 0:
            raise ValueError(f"{key} 应为正整数")
    for role in ("Source", "Target"):
        fields = styles[role]
        if not isinstance(fields["Fontname"], str) or not fields["Fontname"].strip():
            raise ValueError(f"{role}.Fontname 应为非空字符串")
        for key in ("PrimaryColour", "OutlineColour"):
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(fields[key])):
                raise ValueError(f"{role}.{key} 应为 #RRGGBB")
        for key in ("Fontsize", "Outline", "Shadow", "Alignment", "MarginL", "MarginR", "MarginV"):
            value = fields[key]
            if type(value) not in (int, float) or not 0 <= value < math.inf:
                raise ValueError(f"{role}.{key} 应为非负有限数")
            if (key == "Fontsize" and not value) or (key == "Alignment" and value not in range(1, 10)):
                raise ValueError(f"{role}.{key} 超出有效范围")
    lists = {key: cfg[key] for key in ("enabled_rules", "disabled_rules", "placeholders")}
    for i in range(1, 5):
        key = f"SEM_{i:03}"
        for lang in ("en", "zh"):
            lists[key + "." + lang] = cfg["semantic_terms"][key][lang]
    for name, words in lists.items():
        if not isinstance(words, list) or any(not isinstance(s, str) or not s.strip() for s in words):
            raise ValueError(f"{name} 应为非空字符串组成的数组")
        if name.startswith("SEM_") and not words:
            raise ValueError(f"{name} 不能为空，可用 disabled_rules 禁用规则")
    overrides = cfg["severity_overrides"]
    if not isinstance(overrides, dict) or any(v not in ("ERROR", "WARNING", "INFO") for v in overrides.values()):
        raise ValueError("severity_overrides 应将规则映射到 ERROR / WARNING / INFO")
    unknown = set(cfg["enabled_rules"] + cfg["disabled_rules"] + list(overrides)) - RULES
    if unknown:
        raise ValueError(f"未知规则 {sorted(unknown)}")


def load_config(config_path: str | Path | None = None, **overrides: object) -> dict:
    """优先级从低到高为默认配置、用户 JSON、命令行或模块关键字。"""
    cfg = _read(DEFAULT_PATH)
    try:
        _validate(cfg)
        if config_path is not None:
            _merge(cfg, _read(Path(config_path)))
        _merge(cfg, overrides)
        _validate(cfg)
    except (TypeError, KeyError, ValueError) as exc:
        raise ValueError(f"配置错误 {config_path or DEFAULT_PATH}，请检查 {exc}") from exc
    return cfg
