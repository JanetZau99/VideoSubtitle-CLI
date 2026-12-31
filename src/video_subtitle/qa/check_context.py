"""集中处理规则开关、级别和问题定位。"""
from __future__ import annotations

from dataclasses import dataclass

from .models import SubtitleEvent, SubtitleGroup, ValidationIssue, ValidationReport
from .qa_config import ERRORS, INFOS, RULES


@dataclass
class Checks:
    cfg: dict
    report: ValidationReport
    mode: str

    def __post_init__(self) -> None:
        enabled = set(self.cfg["enabled_rules"] or RULES)
        self.active = enabled.difference(self.cfg["disabled_rules"])
        if RULES - self.active:
            self.skip("配置已关闭 " + ", ".join(sorted(RULES - self.active)))

    def skip(self, reason: str) -> None:
        """记录未执行原因，避免每条字幕重复相同说明。"""
        if reason not in self.report.skipped_checks:
            self.report.skipped_checks.append(reason)

    def add(self, code: str, message: str, actual: object, expected: object, suggestion: str,
            group: SubtitleGroup | None = None, event: SubtitleEvent | None = None,
            line: int | None = None) -> None:
        """事件级问题使用原始时间，组级问题使用整组时间。"""
        if code not in self.active:
            return
        default = "ERROR" if code in ERRORS else "INFO" if code in INFOS else "WARNING"
        severity = self.cfg["severity_overrides"].get(code, default)
        where = event or group
        if event:
            line = event.line_number
        elif group:
            line = min(e.line_number for e in group.events)
        self.report.issues.append(ValidationIssue(
            code, severity, group.group_id if group else None, line or None,
            where.start_ms if where else None, where.end_ms if where else None,
            group.source_text if group else "", group.target_text if group else "",
            actual, expected, message, suggestion))
