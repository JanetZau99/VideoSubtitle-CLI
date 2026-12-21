from pathlib import Path
import json
import argparse
from faster_whisper import WhisperModel


import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from video_subtitle.time_utils import format_time_ms


def srt_time(seconds: float) -> str:
    return format_time_ms(round(seconds * 1000), separator=",")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, help="视频或音频文件")
    parser.add_argument("--model", default="small", help="tiny/base/small/medium/large-v3")
    parser.add_argument("--language", default=None, help="例如 zh、en；不填则自动识别")
    parser.add_argument("--output", type=Path, default=None, help="输出文件名前缀")
    args = parser.parse_args()

    output_prefix = args.output or args.input.with_suffix("")

    print(f"加载模型：{args.model}")
    model = WhisperModel(
        args.model,
        device="cpu",
        compute_type="int8",
    )

    segments, info = model.transcribe(
        str(args.input),
        language=args.language,
        beam_size=5,
        vad_filter=True,
        word_timestamps=True,
    )

    segments = list(segments)

    txt_path = Path(str(output_prefix) + ".txt")
    srt_path = Path(str(output_prefix) + ".srt")

    txt_path.write_text(
        "\n".join(segment.text.strip() for segment in segments),
        encoding="utf-8",
    )

    srt_blocks = []
    for index, segment in enumerate(segments, start=1):
        text = segment.text.strip()
        srt_blocks.append(
            f"{index}\n"
            f"{srt_time(segment.start)} --> {srt_time(segment.end)}\n"
            f"{text}\n"
        )

    srt_path.write_text("\n".join(srt_blocks), encoding="utf-8")
    # 导出逐词时间戳 JSON
    json_path = Path(str(output_prefix) + "_words.json")

    word_data = []

    for index, segment in enumerate(segments, start=1):
        word_data.append({
            "id": index,
            "start": segment.start,
            "end": segment.end,
            "text": segment.text.strip(),
            "words": [
                {
                    "word": word.word,
                    "start": word.start,
                    "end": word.end,
                    "probability": word.probability
                }
                for word in (segment.words or [])
            ]
        })

    json_path.write_text(
        json.dumps(word_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"逐词时间戳：{json_path}")
    print(f"识别语言：{info.language}")
    print(f"文字稿：{txt_path}")
    print(f"字幕文件：{srt_path}")


if __name__ == "__main__":
    main()