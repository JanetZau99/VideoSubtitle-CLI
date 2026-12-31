"""解析、检查和报告共用的数据模型。所有时间均为整数毫秒。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SubtitleEvent:
    event_id: int
    line_number: int
    start_ms: int
    end_ms: int
    style: str
    language: str
    raw_text: str
    plain_text: str
    speaker: str = ""
    layer: int = 0
    margins: dict[str, int] = field(default_factory=dict)
    source: str = ""
    target: str = ""
    uncertain: bool = False
    reversed_lines: bool = False
    inline_roles: tuple[str, ...] = ()


@dataclass
class SubtitleGroup:
    group_id: int
    start_ms: int
    end_ms: int
    source_text: str
    target_text: str
    source_event: SubtitleEvent | None
    target_event: SubtitleEvent | None
    duration_ms: int = field(init=False)
    ambiguous: bool = False
    unknown_event: SubtitleEvent | None = None

    def __post_init__(self) -> None:
        self.duration_ms = self.end_ms - self.start_ms

    @property
    def events(self) -> list[SubtitleEvent]:
        """同一原始事件中的两种语言只返回一次。"""
        result = {}
        for event in (self.source_event, self.target_event, self.unknown_event):
            if event:
                result[event.event_id] = event
        return list(result.values())


@dataclass
class SubtitleDocument:
    file_format: str
    encoding: str
    events: list[SubtitleEvent] = field(default_factory=list)
    info: dict[str, str] = field(default_factory=dict)
    styles: dict[str, dict[str, str]] = field(default_factory=dict)
    problems: list[tuple[str, int, str, str]] = field(default_factory=list)
    total_events: int = 0


@dataclass
class ValidationIssue:
    rule_id: str
    severity: str
    group_id: int | None
    line_number: int | None
    start_ms: int | None
    end_ms: int | None
    source_text: str
    target_text: str
    actual_value: object
    expected_value: object
    message: str
    suggestion: str


@dataclass
class ValidationReport:
    file_name: str
    file_format: str
    encoding: str
    total_events: int
    total_groups: int
    total_duration_ms: int
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    issues: list[ValidationIssue] = field(default_factory=list)
    statistics: dict = field(default_factory=dict)
    skipped_checks: list[str] = field(default_factory=list)
