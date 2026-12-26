import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from video_subtitle import cli, clips


HEADER = """[Script Info]
PlayResX: 1920
[V4+ Styles]
Style: Source,Arial,56
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
BODY = r"{\rSource}Hello, world!\N{\rTarget}你好，世界！"


def event(start, end, text=BODY):
    return f"Dialogue: 0,0:00:{start},0:00:{end},Source,,0,0,0,,{text}\n"


class SubtitleClipTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ass = self.root / "双语.ass"
        self.ass.write_text(HEADER + event("00.00", "01.00", "before")
                            + event("00.80", "02.00") + event("02.50", "04.00", "last")
                            + event("03.00", "04.00", "after"), encoding="utf-8-sig")
        self.config = self.root / "clips.txt"
        self.config.write_text("# 说明\n1-3 | 你好:世界\n1.5-2.5\n", encoding="utf-8-sig")
        self.folder = self.root / "片段"
        self.first = self.folder / "01 你好_世界.ass"
        self.second = self.folder / "02.ass"
        self.log = io.StringIO()
        capture = redirect_stdout(self.log)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def run_cli(self, *args):
        with patch.object(sys, "argv", ["video-subtitle", *map(str, args)]):
            cli.main()

    @patch.object(clips.subprocess, "run", side_effect=AssertionError("unexpected FFmpeg"))
    def test_ass_only_and_overlapping_ranges(self, run):
        self.run_cli("--clip-subs", self.ass, "--dry-run")
        self.assertFalse(self.folder.exists())
        self.run_cli("--clip-subs", self.ass)
        self.assertEqual(self.first.read_text(encoding="utf-8-sig"),
                         HEADER + event("00.00", "01.00") + event("01.50", "02.00", "last"))
        self.assertEqual(self.second.read_text(encoding="utf-8-sig"),
                         HEADER + event("00.00", "00.50"))
        run.assert_not_called()

    def test_ass_precision_comments_and_extra_sections(self):
        self.config.write_text("1.006-2.025\n", encoding="utf-8")
        self.ass.write_text(HEADER + event("01.00", "01.01", "tiny")
                            + event("01.10", "02.10")
                            + event("01.10", "02.10", "note").replace("Dialogue:", "Comment:")
                            + "[Fonts]\nfontname: abc\n", encoding="utf-8")
        clips.cut_clips(subtitles=self.ass)
        result = (self.folder / "01.ass").read_text(encoding="utf-8-sig")
        self.assertNotIn("tiny", result)
        self.assertIn(event("00.09", "01.01"), result)
        self.assertIn("Comment: 0,0:00:00.09,0:00:01.01,", result)
        self.assertTrue(result.endswith("[Fonts]\nfontname: abc\n"))

    def test_srt_milliseconds_and_bilingual_lines(self):
        source = self.root / "双语.SRT"
        source.write_text("5\n00:00:01,210 --> 00:00:01,810\nHi!\n你好！\n\n"
                          "7\n00:00:02,000 --> 00:00:03,000\nBye.\n再见。\n", encoding="utf-8")
        config = self.root / "选题.txt"
        config.write_text("1.101-2.234\n", encoding="utf-8")
        self.run_cli("--clip-subs", source, "--clips-file", config, "--output-dir", self.root)
        self.assertEqual((self.root / "01.srt").read_text(encoding="utf-8-sig"),
                         "1\n00:00:00,109 --> 00:00:00,709\nHi!\n你好！\n\n"
                         "2\n00:00:00,899 --> 00:00:01,133\nBye.\n再见。\n")

    def test_empty_and_overwrite(self):
        self.config.write_text("1-3 | 你好:世界\n5-8\n", encoding="utf-8")
        self.folder.mkdir()
        self.first.write_bytes(b"manual")
        clips.cut_clips(subtitles=self.ass)
        self.assertEqual(self.first.read_bytes(), b"manual")
        self.assertIn("没有字幕", self.log.getvalue())
        self.assertFalse(self.second.exists())
        clips.cut_clips(subtitles=self.ass, overwrite=True)
        self.assertIn(BODY, self.first.read_text(encoding="utf-8-sig"))

    def test_original_protected(self):
        source = self.ass.rename(self.root / "02.ass")
        original = source.read_bytes()
        with self.assertRaises(RuntimeError):
            clips.cut_clips(subtitles=source, output_dir=self.root, overwrite=True)
        self.assertEqual(source.read_bytes(), original)

    @patch.object(clips, "get_video_duration_ms", return_value=4000)
    @patch.object(clips, "cut_clip")
    def test_preflight_and_existing_video(self, encode, probe):
        video = self.root / "source.mp4"
        video.write_bytes(b"source")
        invalid = self.root / "bad.ass"
        invalid.write_text(HEADER + "Dialogue: 0,wrong\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "bad.ass 第 7 行"):
            self.run_cli("--clip", video, "--clip-subs", invalid)
        self.assertFalse(self.folder.exists())
        self.folder.mkdir()
        self.first.with_suffix(".mp4").write_bytes(b"existing")
        self.config.write_text("1-3 | 你好:世界\n", encoding="utf-8")
        probe.side_effect = [4000, 2000]
        self.run_cli("--clip", video, "--ass-file", self.ass)
        encode.assert_not_called()
        self.assertTrue(self.first.is_file())

    @patch.object(clips, "get_video_duration_ms", side_effect=[4000, 2000, 1000])
    def test_combined_new_clips(self, probe):
        video = self.root / "source.mp4"
        video.write_bytes(b"source")

        def encode(video, clip, output, **kwargs):
            output.write_bytes(b"new")

        with patch.object(clips, "cut_clip", side_effect=encode):
            self.run_cli("--clip", video, "--clip-subs", self.ass)
        for path in (self.first, self.second):
            self.assertTrue(path.is_file())
            self.assertEqual(path.with_suffix(".mp4").read_bytes(), b"new")
