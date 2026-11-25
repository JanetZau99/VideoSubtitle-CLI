"""Human-review queue and QA report writers."""

import csv
import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List

from ..models import Cue


def write_review_csv(path: Path, cues: List[Cue], translated: List[str], issues: List[Dict[str, Any]]) -> None:
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for issue in issues:
        grouped.setdefault(int(issue["subtitle_index"]), []).append(issue)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["subtitle_index", "start", "end", "category", "severity", "message", "source_cue_ids", "english", "chinese", "audio_verified", "human_confirmed"]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for index in sorted(grouped):
            records = grouped[index]
            if index < 1 or index > len(cues):
                writer.writerow({
                    "subtitle_index": index,
                    "category": ";".join(sorted({str(item["category"]) for item in records})),
                    "severity": ";".join(sorted({str(item["severity"]) for item in records})),
                    "message": " | ".join(str(item["message"]) for item in records),
                })
                continue
            cue = cues[index - 1]
            writer.writerow({
                "subtitle_index": index,
                "start": cue.start,
                "end": cue.end,
                "category": ";".join(sorted({str(item["category"]) for item in records})),
                "severity": ";".join(sorted({str(item["severity"]) for item in records})),
                "message": " | ".join(str(item["message"]) for item in records),
                "source_cue_ids": ",".join(map(str, cue.source_indices)),
                "english": cue.text,
                "chinese": translated[index - 1],
                "audio_verified": "false",
                "human_confirmed": "false",
            })


def write_qa_report(path: Path, issues: List[Dict[str, Any]], config: Dict[str, Any]) -> None:
    payload = {
        "schema_version": 1,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "config": config,
        "issue_count": len(issues),
        "issues": issues,
        "limitations": [
            "This QA does not read video audio and cannot prove that ASR text or timing passed an audio review.",
            "Number, terminology, and length checks are automatic prompts and still require human confirmation.",
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
