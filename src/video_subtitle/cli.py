#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI for video downloads, AI subtitle translation, QA, and ASS output.

This is the unified entry point for subtitle download, translation, QA,
rendering, and video encoding.
It only uses the Python standard library; yt-dlp and FFmpeg are external tools.

Typical usage:
    python video_subtitle_cli.py video.mp4 --srt english.srt
    python video_subtitle_cli.py "https://www.youtube.com/watch?v=..." --auto-subs
    python video_subtitle_cli.py video.mp4 --srt english.srt --subtitle-mode bilingual --provider deepseek

API keys are read from environment variables; defaults are
OPENAI_API_KEY, ANTHROPIC_API_KEY, and DEEPSEEK_API_KEY.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlparse
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Optional

from .time_utils import srt_ms, srt_seconds, srt_to_ass
from .models import Cue, Style
from .io.glossary import glossary_prompt, load_glossary
from .io.manifest import write_manifest
from .pipeline.segmenter import SEGMENTATION_CONFIG, segment_cues
from .pipeline.review import write_qa_report, write_review_csv
from .pipeline.validator import subtitle_quality_issues
from .qa import command as subtitle_qa
from .clips import cut_clips

SRT_TIME = r"\d{2}:\d{2}:\d{2},\d{3}"
SRT_BLOCK = re.compile(
    rf"^\s*(\d+)\s*\n({SRT_TIME})\s*-->\s*({SRT_TIME})(?:[^\n]*)\n([\s\S]*?)\s*$"
)
URL_RE = re.compile(r"^https?://", re.I)

PROMPT_VERSION = "2026-11-25.2"
SEGMENTATION_VERSION = SEGMENTATION_CONFIG["version"]
MIN_REVIEW_DURATION = 1.5
MAX_REVIEW_DURATION = 5.5


DEFAULT_MODELS = {
    "openai": "gpt-4.1-mini",
    "claude": "claude-sonnet-4-5-20250929",
    "deepseek": "deepseek-flash",
    "compatible": "gpt-4.1-mini",
    "ollama": "llama3.1",
}
DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "claude": "https://api.anthropic.com/v1",
    "deepseek": "https://api.deepseek.com",
    "ollama": "http://127.0.0.1:11434/v1",
}
DEFAULT_KEY_VARS = {
    "openai": "OPENAI_API_KEY",
    "claude": "ANTHROPIC_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "compatible": "OPENAI_API_KEY",
    "ollama": "",
}

DEFAULT_TRANSLATION_PROMPT = """You are a professional subtitle translator.
Translate each subtitle from {{source_lang}} to {{target_lang}}.
Preserve meaning, uncertainty, names, numbers, quotations and tone. Do not add explanations.
Keep each result concise and readable in one or two subtitle lines.
Return JSON only in this exact shape: {\"translations\": [\"...\", \"...\"]}.
The array must have exactly one string for each input item and preserve input order.
If the source contains an obvious ASR error, correct it only when context makes the correction clear;
otherwise retain the uncertainty and append [VERIFY]."""


def die(message: str) -> None:
    raise SystemExit(f"Error: {message}")


def ask(prompt: str, default: Optional[str] = None, secret: bool = False) -> str:
    suffix = f" [{default}]" if default is not None else ""
    value = getpass.getpass(f"{prompt}{suffix}: ") if secret else input(f"{prompt}{suffix}: ")
    value = value.strip()
    return value if value else (default or "")


def choose(prompt: str, choices: list[tuple[str, str]], default: str) -> str:
    print(f"\n{prompt}")
    for key, label in choices:
        marker = " (default)" if key == default else ""
        print(f"  {key}. {label}{marker}")
    while True:
        value = input(f"Select [{default}]: ").strip().lower() or default
        if value in {key for key, _ in choices}:
            return value
        print("Enter one of the listed numbers.")


def choose_language(prompt: str, default: str, allow_custom: bool = True) -> str:
    options = [("1", "English (en)", "en"), ("2", "Simplified Chinese (zh-CN)", "zh-CN"),
               ("3", "Japanese (ja)", "ja"), ("4", "Other language", "")]
    choices = [(key, label) for key, label, _ in options]
    selected = choose(prompt, choices, next(key for key, _, value in options if value == default))
    value = next(value for key, _, value in options if key == selected)
    if selected == "4" and allow_custom:
        return ask("Enter the language code", default)
    return value


def choose_local_input() -> str:
    videos = sorted(Path.cwd().glob("*.mp4"))
    if videos:
        choices = [(str(index), video.name) for index, video in enumerate(videos, 1)]
        choices.append(("0", "Enter a video path or YouTube URL manually"))
        selected = choose("Select input video", choices, "1")
        if selected != "0":
            return str(videos[int(selected) - 1])
    return ask("Enter video path or YouTube URL")


def stage(number: int, total: int, title: str, detail: str = "") -> None:
    print("\n" + "=" * 72)
    print(f"[{number}/{total}] {title}")
    if detail:
        print(f"    {detail}")
    print("=" * 72)


def configure_console_encoding() -> None:
    """Keep stage messages readable in Windows PowerShell and redirected logs."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def clean_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("\ufeff", "")
    # Some subtitle sources encode hard spaces as \h. Keep the source file
    # untouched, but never let that transport marker reach SRT/ASS output.
    text = re.sub(r"\\+h", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_srt(path: Path) -> list[Cue]:
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        raise ValueError(f"SRT is empty: {path}")
    cues: list[Cue] = []
    for position, block in enumerate(re.split(r"\n\s*\n", raw.strip()), 1):
        match = SRT_BLOCK.match(block)
        if not match:
            raise ValueError(f"Unable to parse SRT block {position}: {block[:100]!r}")
        index, start, end, text = match.groups()
        if srt_ms(end) <= srt_ms(start):
            raise ValueError(f"Invalid SRT time range: {start} --> {end}")
        cue_index = int(index)
        cleaned = clean_text(text)
        cues.append(Cue(
            cue_index, start, end, cleaned,
            source_indices=[cue_index], original_text=cleaned,
        ))
    return cues


def parse_bilingual_srt(path: Path) -> tuple[list[Cue], list[str]]:
    """Parse the strict two-line bilingual format used by the QA gate."""
    raw = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        raise ValueError(f"SRT is empty: {path}")
    cues: list[Cue] = []
    targets: list[str] = []
    for position, block in enumerate(re.split(r"\n\s*\n", raw.strip()), 1):
        match = SRT_BLOCK.match(block)
        if not match:
            raise ValueError(f"Unable to parse bilingual SRT block {position}: {block[:100]!r}")
        index, start, end, text = match.groups()
        lines = [value.strip() for value in text.splitlines() if value.strip()]
        if len(lines) != 2:
            raise ValueError(f"Subtitle {index} must contain exactly two lines: source above target")
        if srt_ms(end) <= srt_ms(start):
            raise ValueError(f"Invalid SRT time range: {start} --> {end}")
        cue_index = int(index)
        cues.append(Cue(
            cue_index, start, end, clean_text(lines[0]),
            source_indices=[cue_index], original_text=clean_text(lines[0]),
        ))
        targets.append(clean_text(lines[1]))
    return cues, targets


def format_srt(cues: Iterable[Cue]) -> str:
    blocks = []
    for number, cue in enumerate(cues, 1):
        blocks.append(f"{number}\n{cue.start} --> {cue.end}\n{cue.text}")
    return "\n\n".join(blocks) + "\n"


def write_srt(path: Path, cues: Iterable[Cue]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_srt(cues), encoding="utf-8-sig")


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def text_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_existing_bilingual_srt(path: Path) -> None:
    cues, translated = parse_bilingual_srt(path)
    issues = subtitle_quality_issues(cues, translated, glossary=[])
    project_dir = path.parent.parent if path.parent.name in {"intermediate", "output"} else path.parent
    review_dir = project_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    review_path = review_dir / "review_required.csv"
    qa_path = review_dir / "qa.json"
    manifest_path = project_dir / "manifest.json"
    write_review_csv(review_path, cues, translated, issues)
    config = {"mode": "validate", "input": str(path.relative_to(project_dir))}
    write_qa_report(qa_path, issues, config)
    write_manifest(
        manifest_path, path, cues, cues, translated, config,
        {
            "qa": str(qa_path.relative_to(project_dir)),
            "review": str(review_path.relative_to(project_dir)),
            "manifest": str(manifest_path.relative_to(project_dir)),
        }, issues,
    )
    print(f"QA complete: {len(cues)} subtitles, {len(issues)} issues found")
    print(f"QA report: {qa_path}")
    print(f"Human review queue: {review_path}")
    print(f"Manifest：{manifest_path}")


def strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def extract_translations(text: str, expected: int) -> list[str]:
    parsed = json.loads(strip_code_fence(text))
    if isinstance(parsed, dict):
        values = parsed.get("translations", parsed)
        if isinstance(values, dict):
            values = [values.get(str(i), values.get(i)) for i in range(expected)]
    else:
        values = parsed
    if not isinstance(values, list) or len(values) != expected:
        raise ValueError(f"API returned the wrong number of translations: expected {expected}, got {len(values) if isinstance(values, list) else 'a non-list value'}")
    if not all(isinstance(value, str) and value.strip() for value in values):
        raise ValueError("API returned an empty or non-string translation")
    return [re.sub(r"\s*\n\s*", " ", value).strip() for value in values]


def load_translation_prompt(path: Optional[Path], source_lang: str, target_lang: str) -> str:
    """Load a configurable system prompt with double-brace template variables."""
    prompt = path.read_text(encoding="utf-8-sig") if path else DEFAULT_TRANSLATION_PROMPT
    return (prompt
            .replace("{{source_lang}}", source_lang)
            .replace("{{target_lang}}", target_lang)
            .strip())


def http_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int = 180) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={**headers, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            result = json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:800]
        if exc.code in (401, 403):
            raise RuntimeError(f"API authentication failed (HTTP {exc.code}): {detail}") from exc
        if exc.code == 429:
            raise RuntimeError(f"API rate limit or insufficient balance (HTTP 429): {detail}") from exc
        raise RuntimeError(f"API request failed (HTTP {exc.code}): {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"API network request failed: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError("API response is not a JSON object")
    if "error" in result:
        raise RuntimeError(f"API returned an error: {result['error']}")
    return result


def translate_batch(
    provider: str,
    api_key: str,
    model: str,
    source_lang: str,
    target_lang: str,
    batch: list[tuple[int, Cue]],
    context: str,
    base_url: str,
    system_prompt: str,
    temperature: float = 0.1,
    retries: int = 4,
) -> list[str]:
    user = json.dumps({
        "preceding_context": context,
        "segments": [{"id": index, "text": cue.text} for index, cue in batch],
    }, ensure_ascii=False)

    for attempt in range(retries):
        try:
            if provider == "claude":
                payload = {
                    "model": model,
                    "max_tokens": 6000,
                    "system": system_prompt,
                    "messages": [{"role": "user", "content": user}],
                }
                response = http_json(
                    base_url.rstrip("/") + "/messages",
                    payload,
                    {"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                )
                parts = [part.get("text", "") for part in response.get("content", []) if isinstance(part, dict)]
                answer = "".join(parts)
            else:
                payload: dict[str, Any] = {
                    "model": model,
                    "temperature": temperature,
                    "max_tokens": 6000,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user},
                    ],
                }
                if provider in {"openai", "deepseek"}:
                    payload["response_format"] = {"type": "json_object"}
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                response = http_json(
                    base_url.rstrip("/") + "/chat/completions",
                    payload,
                    headers,
                )
                answer = response["choices"][0]["message"]["content"]
            return extract_translations(answer, len(batch))
        except (ValueError, KeyError, RuntimeError) as exc:
            if attempt + 1 == retries:
                raise RuntimeError(f"Translation failed after {retries} retries: {exc}") from exc
            wait = min(30, 2 ** (attempt + 1))
            print(f"  Translation attempt {attempt + 1} failed: {exc}; retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    raise AssertionError("unreachable")


def load_style(path: Optional[Path]) -> Style:
    if not path:
        return Style()
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    base = asdict(Style())
    unknown = set(data) - set(base)
    if unknown:
        raise ValueError(f"Style file contains unknown fields: {', '.join(sorted(unknown))}")
    base.update(data)
    style = Style(**base)
    validate_style(style)
    return style


def validate_style(style: Style) -> None:
    for name in ("source_color", "target_color", "outline_color", "back_color"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", getattr(style, name)):
            raise ValueError(f"{name} must use #RRGGBB format")
    if style.alignment not in range(1, 10):
        raise ValueError("alignment must be an ASS value from 1 to 9")
    if style.outline < 0 or style.shadow < 0:
        raise ValueError("outline and shadow cannot be negative")


def custom_style_interactive() -> Style:
    style = Style()
    print("\nCustom style: press Enter to keep the default. Colors use #RRGGBB.")
    style.source_font = ask("Source font", style.source_font)
    style.target_font = ask("Target font", style.target_font)
    style.source_size = int(ask("Source font size", str(style.source_size)))
    style.target_size = int(ask("Target font size", str(style.target_size)))
    style.source_color = ask("Source color", style.source_color)
    style.target_color = ask("Target color", style.target_color)
    style.outline_color = ask("Outline color", style.outline_color)
    style.outline = int(ask("Outline width", str(style.outline)))
    style.shadow = int(ask("Shadow width", str(style.shadow)))
    style.margin_v = int(ask("Bottom margin", str(style.margin_v)))
    style.margin_l = int(ask("Left/right margin", str(style.margin_l)))
    style.alignment = int(ask("Alignment 1-9", str(style.alignment)))
    validate_style(style)
    return style


def save_style(path: Path, style: Style) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(style), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ass_color(value: str) -> str:
    value = value.lstrip("#")
    rr, gg, bb = value[0:2], value[2:4], value[4:6]
    return f"&H00{bb}{gg}{rr}".upper()


def ass_escape(value: str) -> str:
    value = re.sub(r"\\+h", " ", value)
    return value.replace("\\", "\\\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def build_ass(cues: list[Cue], translated: list[str], mode: str, style: Style, source_label: str, target_label: str) -> str:
    source_style = (
        f"Style: Source,{style.source_font},{style.source_size},{ass_color(style.source_color)},"
        f"{ass_color(style.source_color)},{ass_color(style.outline_color)},{ass_color(style.back_color)},"
        f"{int(style.bold_source)},{int(style.italic_source)},0,0,100,100,{style.spacing},0,1,{style.outline},{style.shadow},"
        f"{style.alignment},{style.margin_l},{style.margin_r},{style.margin_v},1"
    )
    target_style = (
        f"Style: Target,{style.target_font},{style.target_size},{ass_color(style.target_color)},"
        f"{ass_color(style.target_color)},{ass_color(style.outline_color)},{ass_color(style.back_color)},"
        f"{int(style.bold_target)},{int(style.italic_target)},0,0,100,100,{style.spacing},0,1,{style.outline},{style.shadow},"
        f"{style.alignment},{style.margin_l},{style.margin_r},{style.margin_v},1"
    )
    header = f"""[Script Info]
Title: AI Subtitle CLI
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
PlayResX: {style.play_res_x}
PlayResY: {style.play_res_y}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{source_style}
{target_style}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = []
    for cue, target in zip(cues, translated):
        if mode == "source":
            body = r"{\rSource}" + ass_escape(cue.text)
        elif mode == "target":
            body = r"{\rTarget}" + ass_escape(target)
        else:
            body = r"{\rSource}" + ass_escape(cue.text) + r"\N{\rTarget}" + ass_escape(target)
        rows.append(f"Dialogue: 0,{srt_to_ass(cue.start)},{srt_to_ass(cue.end)},Source,,0,0,0,,{body}")
    return header + "\n".join(rows) + "\n"


def output_cues(cues: list[Cue], translated: list[str], mode: str) -> list[Cue]:
    result = []
    for cue, target in zip(cues, translated):
        if mode == "source":
            text = cue.text
        elif mode == "target":
            text = target
        else:
            text = f"{cue.text}\n{target}"
        result.append(Cue(
            len(result) + 1, cue.start, cue.end, text,
            source_indices=list(cue.source_indices),
            original_text=cue.original_text or cue.text,
            change_reason=cue.change_reason,
        ))
    return result


def run_checked(command: list[str], cwd: Optional[Path] = None) -> None:
    print("Running:", subprocess.list2cmdline(command))
    subprocess.run(command, cwd=str(cwd) if cwd else None, check=True)


def download_from_url(url: str, output_dir: Path, source_lang: str, auto_subs: bool) -> tuple[Path, Path]:
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp was not found. Install it and ensure it is on PATH.")
    output_dir.mkdir(parents=True, exist_ok=True)
    before = {p.resolve() for p in output_dir.iterdir()}
    command = [
        "yt-dlp", "--no-playlist", "-S", "res:1080", "--merge-output-format", "mp4",
        "--write-subs", "--sub-langs", source_lang, "--convert-subs", "srt",
        "-P", str(output_dir), "-o", "%(title)s.%(ext)s", url,
    ]
    if auto_subs:
        command.insert(command.index("--write-subs"), "--write-auto-subs")
    run_checked(command)
    new_files = [p for p in output_dir.iterdir() if p.resolve() not in before]
    videos = [p for p in new_files if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
    srts = [p for p in new_files if p.suffix.lower() == ".srt"]
    if not videos:
        videos = [p for p in output_dir.iterdir() if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
    if not srts:
        srts = [p for p in output_dir.glob("*.srt")]
    if not videos or not srts:
        raise RuntimeError("yt-dlp finished but no video or SRT was found. Check the subtitle language code and download log.")
    return sorted(videos, key=lambda p: p.stat().st_mtime)[-1], sorted(srts, key=lambda p: p.stat().st_mtime)[-1]


def find_srt(video: Path, explicit: Optional[Path]) -> Path:
    if explicit:
        if not explicit.is_file():
            raise FileNotFoundError(f"SRT not found: {explicit}")
        return explicit
    candidates = sorted(video.parent.glob(f"{video.stem}*.srt"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError("No SRT found. Use --srt to specify the source-language subtitle file.")
    return candidates[0]


def project_slug(name: str, max_length: int = 100) -> str:
    """Create a Windows-safe, readable work-directory name."""
    value = re.sub(r'[<>:"/\\|?*]+', "_", name)
    value = re.sub(r"\s+", " ", value).strip().rstrip(".")
    return (value[:max_length] or "subtitle_project")


def translation_project_slug(
    source_name: str,
    source_lang: str,
    target_lang: str,
    subtitle_mode: str,
    project_name: Optional[str] = None,
) -> str:
    """Build a stable directory name so translation projects do not collide."""
    if project_name:
        return project_slug(project_name)
    source_part = project_slug(source_name, 68)
    language_part = project_slug(f"{source_lang}-{target_lang}", 20)
    return project_slug(f"{source_part}__{language_part}__{subtitle_mode}")


def url_project_source(url: str) -> str:
    """Return a readable, stable source key before yt-dlp reveals the title."""
    parsed = urlparse(url)
    video_id = parse_qs(parsed.query).get("v", [""])[0]
    if not video_id:
        video_id = parsed.path.strip("/").replace("/", "_") or "video"
    return project_slug(f"{parsed.netloc}_{video_id}", 68)


def workspace_layout(project_dir: Path) -> dict[str, Path]:
    layout = {
        "project": project_dir,
        "source": project_dir / "source",
        "intermediate": project_dir / "intermediate",
        "review": project_dir / "review",
        "output": project_dir / "output",
        "logs": project_dir / "logs",
    }
    for path in layout.values():
        path.mkdir(parents=True, exist_ok=True)
    return layout


def ffmpeg_filter_path(path: Path) -> str:
    """Escape a filename used inside FFmpeg's ass= filter expression."""
    return (path.name.replace("\\", r"\\")
            .replace(":", r"\:")
            .replace(",", r"\,")
            .replace("[", r"\[")
            .replace("]", r"\]"))


def preview_options(preview_start: Optional[str], preview_duration: Optional[float]) -> list[str]:
    if preview_duration is not None and preview_duration <= 0:
        raise ValueError("--preview-duration must be greater than 0")
    if preview_start is None and preview_duration is not None:
        preview_start = "0"
    if preview_start is None:
        return []
    try:
        start = float(preview_start)
    except ValueError as exc:
        raise ValueError("--preview-start must be a number of seconds, for example 312.5") from exc
    if start < 0:
        raise ValueError("--preview-start cannot be negative")
    options = ["-ss", str(start)]
    if preview_duration is not None:
        options.extend(["-t", str(preview_duration)])
    return options


def output_flag(output: Path, overwrite: bool) -> list[str]:
    if output.exists() and not overwrite:
        raise FileExistsError(f"Output already exists: {output}; use --overwrite to replace it")
    return ["-y" if overwrite else "-n"]


def hard_subtitle(
    video: Path,
    ass: Path,
    output: Path,
    overwrite: bool = False,
    crf: int = 20,
    preset: str = "medium",
    audio_bitrate: str = "192k",
    preview_start: Optional[str] = None,
    preview_duration: Optional[float] = None,
) -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg was not found. Install it and ensure it is on PATH.")
    output.parent.mkdir(parents=True, exist_ok=True)
    if not 0 <= crf <= 51:
        raise ValueError("--crf must be between 0 and 51")
    run_checked([
        "ffmpeg", *output_flag(output, overwrite), "-hide_banner",
        *preview_options(preview_start, preview_duration), "-i", str(video.resolve()),
        "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "0", "-map_chapters", "0",
        "-vf", f"ass={ffmpeg_filter_path(ass)}", "-c:v", "libx264", "-preset", preset,
        "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", audio_bitrate,
        "-movflags", "+faststart", str(output.resolve()),
    ], cwd=ass.parent)


def interactive_args(args: argparse.Namespace) -> argparse.Namespace:
    print("=== AI Video Subtitle Pipeline ===")
    if not args.input:
        args.input = choose_local_input()
    args.source_lang = args.source_lang or choose_language("Select source language", "en")
    args.target_lang = args.target_lang or choose_language("Select target language", "zh-CN")
    if not args.subtitle_mode:
        subtitle_key = choose(
            "Select subtitle content", [("1", "Source language only"), ("2", "Target language only"), ("3", "Bilingual")], "3"
        )
        args.subtitle_mode = {"1": "source", "2": "target", "3": "bilingual"}[subtitle_key]
    if args.subtitle_mode != "source":
        if not args.provider:
            provider_key = choose(
                "Select translation provider", [("1", "OpenAI"), ("2", "Claude"), ("3", "DeepSeek"),
                                  ("4", "Ollama local model"), ("5", "OpenAI-compatible API")], "3"
            )
            args.provider = {"1": "openai", "2": "claude", "3": "deepseek", "4": "ollama", "5": "compatible"}[provider_key]
    return args


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Process subtitles in stages, generate ASS, and wait for human review")
    parser.add_argument("input", nargs="?", help="Video path or YouTube URL; omit to enter interactive mode")
    parser.add_argument("--validate-srt", type=Path, help="Run QA on an existing bilingual SRT without downloading, translating, or encoding")
    parser.add_argument("--encode-hard", type=Path, metavar="VIDEO", help="Encode a hard-subtitle video from an approved ASS file")
    parser.add_argument("--ass-file", type=Path, help="ASS subtitle file used with --encode-hard or --clip")
    parser.add_argument("--output-video", type=Path, help="Output video path used with --encode-hard")
    parser.add_argument("--review-confirmed", action="store_true", help="Confirm human review before hard-subtitle encoding")
    parser.add_argument("--srt", type=Path, help="Source-language SRT; optional for URL input")
    parser.add_argument("--work-dir", "--output-dir", dest="output_dir", type=Path,
                        help="Project workspace directory; default ./work/<project-name>")
    parser.add_argument("--project-name", help="Project name used for an isolated workspace directory")
    parser.add_argument("--source-lang", help="Source language code, for example en, ja, or zh-CN")
    parser.add_argument("--target-lang", help="Target language code, for example zh-CN, en, or ja")
    parser.add_argument("--subtitle-mode", choices=["source", "target", "bilingual"], help="Subtitle content mode")
    parser.add_argument("--provider", choices=["openai", "claude", "deepseek", "ollama", "compatible"], help="Translation provider")
    parser.add_argument("--model", help="Model ID; uses the provider default when omitted")
    parser.add_argument("--base-url", help="API base URL; required for compatible provider")
    parser.add_argument("--api-key-env", help="Environment variable containing the API key")
    parser.add_argument("--api-key", help="Pass an API key directly (not recommended; it may enter shell history)")
    parser.add_argument("--prompt-file", type=Path, help="Custom UTF-8 translation system prompt")
    parser.add_argument("--glossary", type=Path, help="Glossary CSV/JSON with source,target,note,version fields")
    parser.add_argument("--review-version", default="0", help="Manual-review or seed version included in cache and manifest")
    parser.add_argument("--temperature", type=float, default=0.1, help="Translation temperature included in the cache fingerprint")
    parser.add_argument("--batch-size", type=int, default=30, help="Number of subtitle items per API request")
    parser.add_argument("--resegment", action="store_true", help="Recombine fragmented ASR subtitles by meaning and duration")
    parser.add_argument("--auto-subs", action="store_true", help="Allow YouTube auto-subtitles as a URL download fallback")
    parser.add_argument("--style-file", type=Path, help="Custom style JSON file")
    parser.add_argument("--save-style", type=Path, help="Save the current style as JSON")
    parser.add_argument("--start-over", action="store_true", help="Ignore and rebuild the translation cache")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing video or subtitle outputs")
    parser.add_argument("--crf", type=int, default=20, help="Hard-subtitle video CRF, from 0 to 51")
    parser.add_argument("--preset", default="medium", help="Video encoder preset")
    parser.add_argument("--audio-bitrate", default="192k", help="Audio bitrate for hard-subtitle video")
    parser.add_argument("--preview-start", help="Start time in seconds for a preview encode")
    parser.add_argument("--preview-duration", type=float, help="Preview duration in seconds")
    parser.add_argument("--dry-run", action="store_true", help="Check input, segmentation, and configuration without API or FFmpeg")
    parser.add_argument("--interactive", action="store_true", help="Enter selection prompts even when parameters are provided")

    parser.add_argument("--clip", type=Path, metavar="VIDEO", help="Extract multiple clips from a local video")
    parser.add_argument("--clip-subs", type=Path, metavar="ASS_OR_SRT",
                        help="Slice existing subtitles alone or together with --clip, using the same TXT")
    parser.add_argument("--clips-file", type=Path, metavar="TXT", help="Path to the clip configuration file")
    
    subtitle_qa.add_arguments(parser)
    return parser


def encode_hard_subtitles(args: argparse.Namespace) -> None:
    video = args.encode_hard.expanduser().resolve()
    ass = args.ass_file.expanduser().resolve() if args.ass_file else None
    if not video.is_file():
        die(f"Video not found: {video}")
    if ass is None:
        die("--encode-hard requires --ass-file")
    if not ass.is_file():
        die(f"ASS file not found: {ass}")
    if not args.review_confirmed:
        die("Hard-subtitle encoding paused: complete human review, then add --review-confirmed")
    output = args.output_video.expanduser().resolve() if args.output_video else ass.parent / "hard_subtitle.mp4"
    stage(1, 2, "Hard-subtitle encoding", f"Input video: {video.name}\nASS: {ass.name}")
    hard_subtitle(
        video, ass, output,
        overwrite=args.overwrite,
        crf=args.crf,
        preset=args.preset,
        audio_bitrate=args.audio_bitrate,
        preview_start=args.preview_start,
        preview_duration=args.preview_duration,
    )
    stage(2, 2, "Hard-subtitle encoding complete", f"Output file: {output}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    other_mode = args.clip or args.clip_subs or args.encode_hard or args.validate_srt
    if args.validate and (other_mode or args.input or args.interactive or args.srt or args.ass_file
                          or args.clips_file or args.subtitle_mode):
        parser.error("--validate accepts a single ASS/SRT path or directory. Use --mode to select languages.")
    if not args.validate and (args.batch or args.mode != "auto"):
        parser.error("--batch and --mode require --validate")
    custom_qa = (args.qa_config or args.strict or args.format != "all"
                 or any(key in vars(args) for key in subtitle_qa.OVERRIDES))
    if other_mode and custom_qa:
        parser.error("Use --validate or the subtitle generation workflow for V1.1 QA options")
    if not other_mode:
        # 在下载或翻译前检查配置，防止最后才发现参数错误。
        try:
            qa_config = subtitle_qa.config_from_args(args)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    if args.validate:
        status = subtitle_qa.check_existing(args, qa_config)
        if status:
            raise SystemExit(status)
        return

    if args.clips_file and not (args.clip or args.clip_subs):
        parser.error("--clips-file requires --clip or --clip-subs")

    if args.clip or args.clip_subs:
        if args.clip_subs and args.ass_file:
            parser.error("Choose either --clip-subs or --ass-file")
        if (
            args.input
            or args.encode_hard
            or args.validate_srt
            or args.interactive
            or args.srt
        ):
            parser.error("Clipping cannot be combined with other modes. Use --clip-subs for subtitles.")

        if not 0 <= args.crf <= 51:
            parser.error("--crf must be between 0 and 51")

        cut_clips(
            video=args.clip,
            subtitles=args.clip_subs or args.ass_file,
            clips_file=args.clips_file,
            output_dir=args.output_dir,
            overwrite=args.overwrite,
            dry_run=args.dry_run,
            crf=args.crf,
            preset=args.preset
        )

        return

    if args.encode_hard:
        encode_hard_subtitles(args)
        return
    if args.validate_srt:
        validate_path = args.validate_srt.expanduser().resolve()
        if not validate_path.is_file():
            die(f"Bilingual SRT not found: {validate_path}")
        stage(1, 1, "Standalone QA review", f"Input file: {validate_path.name}")
        validate_existing_bilingual_srt(validate_path)
        return
    if not args.input or args.interactive:
        args = interactive_args(args)
    if not args.source_lang:
        args.source_lang = "en"
    if not args.target_lang:
        args.target_lang = "zh-CN"
    if not args.subtitle_mode:
        args.subtitle_mode = "bilingual"
    run_output_qa = subtitle_qa.supported_output(args.source_lang, args.target_lang, args.subtitle_mode)
    if custom_qa and not run_output_qa:
        parser.error("V1.1 output QA supports English source and Chinese target subtitles")
    if args.subtitle_mode != "source" and not args.provider:
        args.provider = "deepseek"
    if not args.input:
        die("A video path or URL is required")
    if args.batch_size < 1 or args.batch_size > 60:
        die("--batch-size must be between 1 and 60")
    if not 0 <= args.temperature <= 2:
        die("--temperature must be between 0 and 2")
    if not 0 <= args.crf <= 51:
        die("--crf must be between 0 and 51")

    total_stages = 7
    stage(1, total_stages, "Prepare input", "Check video path, subtitle path, and run parameters")
    input_value = str(args.input)
    if URL_RE.match(input_value):
        default_project = translation_project_slug(
            url_project_source(input_value), args.source_lang, args.target_lang,
            args.subtitle_mode, args.project_name,
        )
        project_dir = (args.output_dir or (Path.cwd() / "work" / default_project)).resolve()
        layout = workspace_layout(project_dir)
        stage(2, total_stages, "Acquire source subtitles", f"Downloading with yt-dlp to: {layout['source']}")
        video, source_srt = download_from_url(input_value, layout["source"], args.source_lang, args.auto_subs)
    else:
        video = Path(input_value).expanduser().resolve()
        if not video.is_file():
            die(f"Video not found: {video}")
        source_srt = find_srt(video, args.srt.resolve() if args.srt else None)
        default_project = translation_project_slug(
            video.stem, args.source_lang, args.target_lang,
            args.subtitle_mode, args.project_name,
        )
        project_dir = (args.output_dir or (Path.cwd() / "work" / default_project)).resolve()
        layout = workspace_layout(project_dir)
    if not URL_RE.match(input_value):
        stage(2, total_stages, "Read source subtitles", f"Video: {video.name}\nSubtitle: {source_srt.name}\nWorkspace: {project_dir}")

    intermediate_dir = layout["intermediate"]
    review_dir = layout["review"]
    output_dir = layout["output"]

    glossary_path = args.glossary.expanduser().resolve() if args.glossary else None
    glossary_entries, glossary_version = load_glossary(glossary_path)

    stage(3, total_stages, "Parse and resegment", "Read subtitles and build the original cue mapping")
    source_cues = parse_srt(source_srt)
    cues = segment_cues(source_cues) if args.resegment else [
        Cue(
            i + 1, c.start, c.end, c.text,
            source_indices=list(c.source_indices or [c.index]),
            original_text=c.original_text or c.text,
        )
        for i, c in enumerate(source_cues)
    ]
    print(f"    Original subtitles: {len(source_cues)}; processed: {len(cues)}")
    if args.resegment:
        durations = [srt_seconds(c.end) - srt_seconds(c.start) for c in cues]
        print(f"    Segment duration: {min(durations):.2f}–{max(durations):.2f}s; over 5.5s: {sum(d > 5.5 for d in durations)}")
    if args.dry_run:
        print("\nDry run complete: no API or FFmpeg was called.")
        return

    translated = [c.text for c in cues]
    provider = None
    model = None
    cache_path = None
    if args.subtitle_mode != "source":
        provider = args.provider or "deepseek"
        key_var = args.api_key_env or DEFAULT_KEY_VARS[provider]
        api_key = args.api_key or os.environ.get(key_var, "").strip()
        if not api_key and args.interactive and provider != "ollama":
            api_key = ask(f"Enter {key_var}", secret=True)
        if not api_key and provider != "ollama":
            die(f"Missing API key. Set {key_var} or use --api-key-env to specify another variable.")
        model = args.model or DEFAULT_MODELS[provider]
        if provider == "compatible" and not args.base_url:
            die("--provider compatible requires --base-url")
        base_url = args.base_url or DEFAULT_BASE_URLS[provider]
        prompt_path = args.prompt_file.resolve() if args.prompt_file else None
        if prompt_path and not prompt_path.is_file():
            die(f"Prompt file not found: {prompt_path}")
        system_prompt = load_translation_prompt(prompt_path, args.source_lang, args.target_lang)
        glossary_text = glossary_prompt(glossary_entries)
        if glossary_text:
            system_prompt = f"{system_prompt}\n\n{glossary_text}"
        cache_path = intermediate_dir / "translation_cache.json"
        cache_key = {
            "source_sha256": fingerprint(source_srt), "provider": provider, "model": model,
            "base_url": base_url.rstrip("/"), "temperature": args.temperature,
            "source_lang": args.source_lang, "target_lang": args.target_lang,
            "count": len(cues),
            "segmentation": {"enabled": args.resegment, **SEGMENTATION_CONFIG,
                            "min_review_duration": MIN_REVIEW_DURATION, "max_review_duration": MAX_REVIEW_DURATION},
            "prompt_version": PROMPT_VERSION,
            "prompt_sha256": text_fingerprint(system_prompt),
            "glossary_version": glossary_version,
            "glossary_sha256": fingerprint(glossary_path) if glossary_path else "none",
            "manual_review_version": args.review_version,
        }
        cache: dict[str, Any] = {"fingerprint": cache_key, "items": {}}
        if cache_path.exists() and not args.start_over:
            try:
                loaded_cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                die(f"Translation cache is corrupted: {cache_path}; use --start-over to rebuild ({exc})")
            if not isinstance(loaded_cache, dict) or loaded_cache.get("fingerprint") != cache_key:
                die(f"Translation cache configuration does not match: {cache_path}; use --start-over to rebuild")
            if not isinstance(loaded_cache.get("items"), dict):
                die(f"Translation cache has no items: {cache_path}; use --start-over to rebuild")
            cache = loaded_cache
        elif args.start_over and cache_path.exists():
            cache_path.unlink()
        stage(4, total_stages, "AI translation", f"Provider: {provider}; model: {model}; batch size: {args.batch_size}")
        for offset in range(0, len(cues), args.batch_size):
            batch = [(i, cues[i]) for i in range(offset, min(offset + args.batch_size, len(cues))) if str(i) not in cache["items"]]
            if batch:
                context = " ".join(c.text for c in cues[max(0, offset - 4):offset])[-900:]
                values = translate_batch(provider, api_key, model, args.source_lang, args.target_lang,
                                         batch, context, base_url, system_prompt, temperature=args.temperature)
                for (index, _), value in zip(batch, values):
                    cache["items"][str(index)] = value
                temp = cache_path.with_suffix(cache_path.suffix + ".tmp")
                temp.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(cache_path)
            print(f"    Translation progress: {min(offset + args.batch_size, len(cues))}/{len(cues)}")
        translated = [cache["items"][str(i)] for i in range(len(cues))]
        print(f"    Translation cache: {cache_path}")
    else:
        stage(4, total_stages, "Skip AI translation", "Source-language-only mode is active")

    stage(5, total_stages, "Automatic QA", "Check timing, numbers, length, CPS, terminology, and original cue coverage")
    qa_glossary = glossary_entries if args.subtitle_mode != "source" else []
    issues = subtitle_quality_issues(cues, translated, source_cues, qa_glossary)
    print(f"    QA found {len(issues)} issues; these items require human review")

    subtitle_cues = output_cues(cues, translated, args.subtitle_mode)
    srt_out = intermediate_dir / "bilingual.srt"
    qa_path = review_dir / "qa.json"
    review_path = review_dir / "review_required.csv"
    manifest_path = project_dir / "manifest.json"
    ass_out = output_dir / "bilingual.ass"
    style = load_style(args.style_file.resolve()) if args.style_file else Style()
    if args.save_style:
        save_style(args.save_style.resolve(), style)
    ass_text = build_ass(cues, translated, args.subtitle_mode, style, args.source_lang, args.target_lang)

    stage(6, total_stages, "Generate review materials", "Write SRT, ASS, QA report, review queue, and manifest")
    write_srt(srt_out, subtitle_cues)
    ass_out.write_text(ass_text, encoding="utf-8-sig")
    artifacts = {
        "srt": str(srt_out.relative_to(project_dir)),
        "ass": str(ass_out.relative_to(project_dir)),
        "qa": str(qa_path.relative_to(project_dir)),
        "review": str(review_path.relative_to(project_dir)),
        "manifest": str(manifest_path.relative_to(project_dir)),
    }
    if cache_path:
        artifacts["translation_cache"] = str(cache_path.relative_to(project_dir))
    pipeline_config = {
        "project_id": project_dir.name,
        "project_name": args.project_name or video.stem,
        "source_lang": args.source_lang, "target_lang": args.target_lang,
        "subtitle_mode": args.subtitle_mode, "video_mode": "ass_only_pending_review",
        "provider": provider, "model": model, "temperature": args.temperature if provider else None,
        "prompt_version": PROMPT_VERSION if provider else None,
        "glossary": str(glossary_path) if glossary_path else None,
        "glossary_version": glossary_version, "review_version": args.review_version,
        "resegment": args.resegment,
        "segmentation": {**SEGMENTATION_CONFIG, "min_review_duration": MIN_REVIEW_DURATION,
                          "max_review_duration": MAX_REVIEW_DURATION},
        "style": asdict(style), "hard_subtitle_requires_review_confirmation": True,
        "workspace": ".",
        "workspace_layout": {
            "source": str(layout["source"].relative_to(project_dir)),
            "intermediate": str(intermediate_dir.relative_to(project_dir)),
            "review": str(review_dir.relative_to(project_dir)),
            "output": str(output_dir.relative_to(project_dir)),
            "logs": str(layout["logs"].relative_to(project_dir)),
        },
    }
    if run_output_qa:
        try:
            checks = subtitle_qa.check_generated(
                (srt_out, ass_out), project_dir, qa_config, args.subtitle_mode, args.format, artifacts,
            )
        except (OSError, ValueError) as exc:
            parser.error(f"Subtitle QA failed: {exc}")
        pipeline_config["subtitle_qa"] = {"version": "1.1", "results": checks}
    else:
        reason = "V1.1 QA skipped for this language combination"
        print(f"    {reason}")
        pipeline_config["subtitle_qa"] = {"version": "1.1", "skipped": reason}
    write_review_csv(review_path, cues, translated, issues)
    write_qa_report(qa_path, issues, pipeline_config)
    write_manifest(manifest_path, source_srt, source_cues, cues, translated, pipeline_config, artifacts, issues)
    print(f"    ASS: {ass_out}")
    print(f"    QA: {qa_path}")
    print(f"    Review queue: {review_path}")
    print(f"    Manifest: {manifest_path}")

    stage(7, total_stages, "Wait for human review", "The workflow is paused; no video was generated")
    print("    Check the QA report, review_required.csv, and bilingual.ass first.")
    print("    After review, use --encode-hard + --review-confirmed to encode hard subtitles.")
    if args.strict and any(r["error_count"] or r["warning_count"] for r in checks.values()):
        raise SystemExit(1)


def run() -> None:
    configure_console_encoding()
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        die(str(exc))


if __name__ == "__main__":
    run()
