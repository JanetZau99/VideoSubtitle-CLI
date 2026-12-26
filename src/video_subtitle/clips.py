"""Batch extraction of video and subtitle clips from a UTF-8 text file."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from .models import ClipSpec
from .subtitle_clips import load_subtitles, write_subtitle_clip
from .time_utils import format_time_ms, parse_time_ms


def validate_range(clip: ClipSpec) -> None:
    label = f"片段 {clip.index}"
    if clip.start_ms < 0 or clip.end_ms <= clip.start_ms:
        raise ValueError(f"{label} 需要满足 0 ≤ 开始时间 < 结束时间")


def parse_clip_line(line: str, index: int) -> ClipSpec:
    time_range, _, title = line.partition("|")
    start, _, end = time_range.partition("-")
    if not start.strip() or not end.strip():
        raise ValueError("应填写 开始时间-结束时间，可追加 | 标题")
    clip = ClipSpec(index, parse_time_ms(start), parse_time_ms(end), title.strip() or None)
    validate_range(clip)
    return clip


def read_clips(path: Path) -> list[ClipSpec]:
    clips = []
    with path.open(encoding="utf-8-sig") as file:
        for number, line in enumerate(file, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                clip = parse_clip_line(line, len(clips) + 1)
            except ValueError as error:
                raise ValueError(f"{path.name} 第 {number} 行错误：{error}") from error
            clip.line_number = number
            clips.append(clip)
    if not clips:
        raise ValueError(f"{path.name} 中没有有效的剪辑片段")
    return clips


def build_clip_filename(clip: ClipSpec) -> str:
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", clip.title or "").strip()
    suffix = f" {title}" if title else ""
    return f"{clip.index:02d}{suffix}.mp4"


def get_video_duration_ms(video: Path, *, video_stream: bool = False) -> int:
    """Check that a timed video stream exists, including for silent videos."""
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "V:0",
        "-show_entries", "stream=index,duration:format=duration", "-of", "json", str(video)
    ], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError(f"无法读取 {video.name}：{result.stderr.strip()}")
    info = json.loads(result.stdout)
    if not info.get("streams"):
        raise ValueError(f"{video.name} 没有视频流")
    stream = info["streams"][0].get("duration")
    container = info.get("format", {}).get("duration")
    value = stream if video_stream else (container or stream)
    if not value or value == "N/A":
        raise ValueError(f"无法确定视频时长：{video.name}")
    duration = round(float(value) * 1000)
    if duration <= 0:
        raise ValueError(f"视频时长无效：{video.name}")
    return duration


def validate_clips(clips: list[ClipSpec], duration_ms: int) -> None:
    for clip in clips:
        validate_range(clip)
        if clip.end_ms > duration_ms:
            line = f"（第 {clip.line_number} 行）" if clip.line_number else ""
            raise ValueError(f"片段 {clip.index}{line} 结束时间超过视频总时长 "
                             f"{format_time_ms(duration_ms)}")


def validate_output(path: Path, expected_ms: int) -> None:
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f"输出文件为空或不存在：{path.name}")
    actual_ms = get_video_duration_ms(path, video_stream=True)
    # Allow for rounding to the nearest video frame.
    if abs(actual_ms - expected_ms) > 100:
        raise ValueError(f"{path.name} 时长不符，预期 {expected_ms} ms，实际 {actual_ms} ms")


def resolve_clip_paths(source: Path, clips_file: Path | None,
                       output_dir: Path | None) -> tuple[Path, Path, Path]:
    source = source.expanduser().resolve()
    config = (clips_file or source.parent / "clips.txt").expanduser().resolve()
    folder = (output_dir or source.parent / "片段").expanduser().resolve()
    for path in (source, config):
        if not path.is_file():
            raise FileNotFoundError(f"文件不存在：{path}")
    if folder.exists() and not folder.is_dir():
        raise NotADirectoryError(f"输出路径不是文件夹：{folder}")
    return source, config, folder


def cut_clip(
        video: Path,
        clip: ClipSpec,
        output: Path,
        crf: int = 20,
        preset: str = "medium",
        overwrite: bool = False
) -> None:

    start = clip.start_ms / 1000
    duration = clip.duration_ms / 1000

    command = [
        "ffmpeg",
        "-nostdin",
        "-y" if overwrite else "-n",

        "-ss", f"{start:.3f}",
        "-i", str(video),
        "-t", f"{duration:.3f}",

        "-map", "0:v:0",
        "-map", "0:a:0?",

        "-c:v", "libx264",
        "-crf", str(crf),
        "-preset", preset,

        "-c:a", "aac",
        "-b:a", "192k",

        "-movflags", "+faststart",

        str(output)
    ]

    subprocess.run(command, check=True)


def process_clip(video: Path, clip: ClipSpec, output: Path, *, crf: int,
                 preset: str, overwrite: bool, dry_run: bool) -> str:
    if output.resolve() == video or (output.exists() and output.samefile(video)):
        raise ValueError("输出文件与原始视频相同")
    if output.exists():
        if not output.is_file():
            raise ValueError("输出路径不是普通文件")
        if not overwrite:
            try:
                validate_output(output, clip.duration_ms)
            except ValueError as error:
                raise ValueError(f"{error}，请检查后使用 --overwrite") from error
            return "Skipped"
    if dry_run:
        return "Planned"

    stat = video.stat()
    identity = [str(video), stat.st_size, stat.st_mtime_ns, clip.start_ms,
                clip.end_ms, crf, preset, output.name, "libx264-aac192k-v1"]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    cache = output.parent / ".clip-cache"
    cache.mkdir(exist_ok=True)
    partial = cache / f"{key}.partial.mp4"
    ready = cache / f"{key}.ready"
    for path in (partial, ready):
        if path.is_symlink() or (path.exists() and
                (not path.is_file() or path.samefile(video) or path.stat().st_nlink > 1)):
            raise ValueError(f"临时文件路径冲突：{path}")

    # Only a successful FFmpeg run can mark a file as reusable.
    reuse = False
    if partial.exists() and ready.exists():
        metadata = partial.stat()
        if ready.read_text(encoding="ascii") == f"{metadata.st_size}:{metadata.st_mtime_ns}":
            try:
                validate_output(partial, clip.duration_ms)
                reuse = True
            except ValueError:
                pass
    if reuse:
        print("      Reusing verified temporary video.")
    else:
        ready.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
        cut_clip(video, clip, partial, crf=crf, preset=preset, overwrite=overwrite)
        validate_output(partial, clip.duration_ms)
        metadata = partial.stat()
        ready.write_text(f"{metadata.st_size}:{metadata.st_mtime_ns}", encoding="ascii")

    # Keep the old output intact until the new clip has passed validation.
    if overwrite:
        partial.replace(output)
    else:
        if output.exists():
            raise FileExistsError(output)
        partial.rename(output)
    ready.unlink(missing_ok=True)
    return "Completed"


def print_summary(total: int, counts: dict[str, int], failures: list[tuple[str, str]],
                  dry_run: bool) -> None:
    label = "Planned" if dry_run else "Completed"
    print("\nClip extraction preview" if dry_run else "\nClip extraction finished")
    print(f"{label}: {counts[label]}\nSkipped: {counts['Skipped']}")
    print(f"Failed: {len(failures)}\nTotal: {total}")
    for name, message in failures:
        print(f"  {name}: {message}")


def cut_clips(video: Path | None = None, clips_file: Path | None = None, output_dir: Path | None = None,
              overwrite: bool = False, dry_run: bool = False, crf: int = 20,
              preset: str = "medium", subtitles: Path | None = None) -> None:
    """Validate the whole plan before starting any encodes."""
    if not 0 <= crf <= 51:
        raise ValueError("--crf must be between 0 and 51")
    source = video or subtitles
    if source is None:
        raise ValueError("请提供视频或字幕文件")
    source, config, folder = resolve_clip_paths(source, clips_file, output_dir)
    clips = read_clips(config)
    if subtitles:
        subtitles = subtitles.expanduser().resolve()
        render = load_subtitles(subtitles)
        print(f"Subtitles: {subtitles.name}")
    if video:
        video = source
        duration_ms = get_video_duration_ms(video)
        validate_clips(clips, duration_ms)
        print(f"Video: {video.name}\nDuration: {format_time_ms(duration_ms)}")
    if not dry_run:
        folder.mkdir(parents=True, exist_ok=True)

    print(f"Total clips: {len(clips)}\nOutput: {folder}")
    print(f"Overwrite: {overwrite}\nDry run: {dry_run}")
    counts = {"Completed": 0, "Skipped": 0, "Planned": 0}
    failures = []
    for clip in clips:
        output = folder / build_clip_filename(clip)
        filename = output.name if video else output.with_suffix(source.suffix.lower()).name
        print(f"\n[{clip.index}/{len(clips)}] {filename}")
        print(f"      {format_time_ms(clip.start_ms)} - {format_time_ms(clip.end_ms)}"
              f" ({clip.duration_ms / 1000:g}s)")
        try:
            status = "Skipped"
            if video:
                status = process_clip(video, clip, output, crf=crf, preset=preset,
                                      overwrite=overwrite, dry_run=dry_run)
                if subtitles:
                    print(f"      Video: {status}")
            # Existing MP4s can still need a new sidecar subtitle.
            if subtitles:
                sub_output = output.with_suffix(subtitles.suffix.lower())
                filename = sub_output.name
                text, count = render(clip)
                print(f"      {filename if video else 'Subtitles'}: {count} 条字幕")
                sub_status = write_subtitle_clip(subtitles, sub_output, text, count,
                                                 overwrite=overwrite, dry_run=dry_run)
                if status == "Skipped":
                    status = sub_status
            counts[status] += 1
            print(f"      {status}.")
        except (subprocess.SubprocessError, OSError, ValueError, RuntimeError) as error:
            failures.append((filename, str(error)))
            print(f"      Failed: {error}")
    print_summary(len(clips), counts, failures, dry_run)
    if failures:
        raise RuntimeError(f"{len(failures)} 个片段处理失败")
