"""Traceable project manifest writer."""

import datetime as dt
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from ..models import Cue


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(
    path: Path,
    source_path: Path,
    source_cues: List[Cue],
    cues: List[Cue],
    translated: List[str],
    config: Dict[str, Any],
    artifacts: Dict[str, str],
    issues: List[Dict[str, Any]],
) -> None:
    records = []
    for cue, target in zip(cues, translated):
        records.append({
            "subtitle_index": cue.index,
            "start": cue.start,
            "end": cue.end,
            "source_cue_ids": cue.source_indices,
            "english": cue.text,
            "english_original": cue.original_text or cue.text,
            "english_modified": cue.text != (cue.original_text or cue.text),
            "change_reason": cue.change_reason,
            "chinese": target,
            "audio_verified": False,
            "human_confirmed": False,
            "translation_review_required": any(int(issue["subtitle_index"]) == cue.index for issue in issues),
        })
    payload = {
        "schema_version": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "source": {"path": str(source_path.resolve()), "sha256": file_sha256(source_path), "cue_count": len(source_cues)},
        "processed_cue_count": len(cues),
        "config": config,
        "artifacts": artifacts,
        "qa": {
            "issue_count": len(issues),
            "review_required_count": sum(1 for issue in issues if issue["severity"] == "review"),
            "audio_checked": False,
            "factual_verification": "manual_required",
        },
        "records": records,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
