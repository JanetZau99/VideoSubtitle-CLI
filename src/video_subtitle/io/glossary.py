"""Versioned glossary loading and prompt rendering."""

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, List, Optional, Tuple

from ..models import GlossaryEntry


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_glossary(path: Optional[Path]) -> Tuple[List[GlossaryEntry], str]:
    if not path:
        return [], "none"
    if not path.is_file():
        raise FileNotFoundError(f"Glossary not found: {path}")
    raw = path.read_text(encoding="utf-8-sig")
    explicit_version = ""
    if path.suffix.lower() == ".json":
        data: Any = json.loads(raw)
        if isinstance(data, dict) and "entries" in data:
            explicit_version = str(data.get("version", ""))
            rows = data["entries"]
        elif isinstance(data, dict):
            explicit_version = str(data.get("version", "")) if "version" in data else ""
            rows = [{"source": key, "target": value} for key, value in data.items() if key != "version"]
        else:
            rows = data
    else:
        rows = list(csv.DictReader(raw.splitlines()))
    if not isinstance(rows, list):
        raise ValueError("Glossary must be a JSON array, JSON mapping, or CSV file")
    entries: List[GlossaryEntry] = []
    for position, row in enumerate(rows, 2):
        if not isinstance(row, dict):
            raise ValueError(f"Glossary row {position} is not an object")
        source = str(row.get("source", "")).strip()
        target = str(row.get("target", "")).strip()
        note = str(row.get("note", "")).strip()
        version = str(row.get("version", "")).strip()
        if not source or not target:
            raise ValueError(f"Glossary row {position} requires source and target")
        entries.append(GlossaryEntry(source, target, note, version))
    version = explicit_version or next((entry.version for entry in entries if entry.version), "")
    return entries, version or file_sha256(path)[:16]


def glossary_prompt(entries: List[GlossaryEntry]) -> str:
    if not entries:
        return ""
    lines = ["Use this terminology glossary consistently; do not replace entries with synonyms:"]
    for entry in entries:
        note = f" ({entry.note})" if entry.note else ""
        lines.append(f"- {entry.source} -> {entry.target}{note}")
    return "\n".join(lines)
