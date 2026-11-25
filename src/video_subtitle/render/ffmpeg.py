"""Safe FFmpeg command construction boundary."""

from pathlib import Path


def filter_path(path: Path) -> str:
    """Escape a local filename used in an FFmpeg filter expression."""
    return (path.name.replace("\\", r"\\")
            .replace(":", r"\:")
            .replace(",", r"\,")
            .replace("[", r"\[")
            .replace("]", r"\]"))


def output_flag(output: Path, overwrite: bool) -> str:
    if output.exists() and not overwrite:
        raise FileExistsError(f"Output already exists: {output}; use overwrite explicitly")
    return "-y" if overwrite else "-n"
