import io
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from video_subtitle import clips as c
from video_subtitle.time_utils import format_time_ms, parse_time_ms, srt_to_ass


class ClipTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.video = self.root / "source.mp4"
        self.video.write_bytes(b"source")
        self.config = self.root / "clips.txt"
        self.config.write_text("# test\n\n0-1\n", encoding="utf-8-sig")
        self.out = self.root / "片段"
        self.output = self.out / "01.mp4"
        self.log = io.StringIO()
        capture = redirect_stdout(self.log)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def test_times(self):
        for value, ms in [("90", 90000), ("90:30", 5430000), ("1:02:03.45", 3723450),
                          ("0.001", 1), ("01:30.5", 90500)]:
            self.assertEqual(parse_time_ms(value), ms)
            self.assertEqual(parse_time_ms(format_time_ms(ms)), ms)
        self.assertEqual(format_time_ms(90500, ","), "00:01:30,500")
        self.assertEqual(srt_to_ass("00:59:59,995"), "1:00:00.00")

    def test_invalid(self):
        for value in ("-1", "1:60", "1:60:00", "NaN", "Inf", "1.0001", "abc", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_time_ms(value)
        for value in ("1", "1-", "1-1", "2-1", "-2", "1-2-3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                c.parse_clip_line(value, 1)

    def test_config(self):
        clip, = c.read_clips(self.config)
        self.assertEqual((clip.index, clip.line_number, c.build_clip_filename(clip)), (1, 3, "01.mp4"))
        self.assertEqual(c.build_clip_filename(c.parse_clip_line("1-2|A:B?~\x01x", 2)),
                         "02 A_B_~_x.mp4")
        self.config.write_text("\n#test\nabc-3")
        with self.assertRaisesRegex(ValueError, "clips.txt 第 3 行"):
            c.read_clips(self.config)
        self.config.write_text("#test\n")
        with self.assertRaises(ValueError):
            c.read_clips(self.config)

    @patch.object(c.subprocess, "run")
    def test_command(self, run):
        c.cut_clip(self.video, c.parse_clip_line("1.25-3.5", 1), self.output, overwrite=True)
        args = run.call_args.args[0]
        i = args.index("-t")
        self.assertEqual(args[i:i+4], ["-t", "2.250", "-map", "0:v:0"])
        self.assertIn("0:a:0?", args)
        self.assertIn("-y", args)

    @patch.object(c, "get_video_duration_ms", return_value=1000)
    @patch.object(c, "cut_clip")
    def test_preview_and_preflight(self, encode, probe):
        c.cut_clips(self.video, dry_run=True)
        self.config.write_text("0-1\n1-2")
        with self.assertRaisesRegex(ValueError, "第 2 行"):
            c.cut_clips(self.video)
        encode.assert_not_called()
        self.assertFalse(self.out.exists())

    @staticmethod
    def encode(video, clip, output, **kwargs):
        output.write_bytes(b"new")

    @patch.object(c, "get_video_duration_ms", return_value=1000)
    def test_resume(self, probe):
        with patch.object(c, "cut_clip", side_effect=self.encode) as encode:
            with patch.object(Path, "rename", side_effect=PermissionError("locked")):
                with self.assertRaises(RuntimeError):
                    c.cut_clips(self.video)
            c.cut_clips(self.video)
            c.cut_clips(self.video)
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(self.output.read_bytes(), b"new")
            c.cut_clips(self.video, overwrite=True)
            self.assertTrue(encode.call_args.kwargs["overwrite"])
            self.assertEqual(encode.call_count, 2)

    @patch.object(c, "get_video_duration_ms", return_value=1000)
    def test_changed_settings(self, probe):
        with patch.object(c, "cut_clip", side_effect=self.encode) as encode:
            with patch.object(Path, "rename", side_effect=PermissionError("locked")):
                with self.assertRaises(RuntimeError):
                    c.cut_clips(self.video)
            c.cut_clips(self.video, crf=22)
            self.assertEqual(encode.call_count, 2)

    @patch.object(c, "get_video_duration_ms", return_value=2000)
    def test_changed_range(self, probe):
        self.config.write_text("0-2")
        with patch.object(c, "cut_clip", side_effect=self.encode) as encode:
            with patch.object(Path, "rename", side_effect=PermissionError("locked")):
                with self.assertRaises(RuntimeError):
                    c.cut_clips(self.video)
            self.config.write_text("0.05-2")
            c.cut_clips(self.video)
            self.assertEqual(encode.call_count, 2)

    @patch.object(c, "get_video_duration_ms", return_value=1000)
    def test_failure_preserves_output_and_continues(self, probe):
        self.out.mkdir()
        self.output.write_bytes(b"old")
        self.config.write_text("0-1\n0-1")
        def encode(video, clip, output, **kwargs):
            output.write_bytes(b"new")
            if clip.index == 1:
                raise RuntimeError("interrupted")
        with patch.object(c, "cut_clip", side_effect=encode), self.assertRaises(RuntimeError):
            c.cut_clips(self.video, overwrite=True)
        self.assertEqual(self.output.read_bytes(), b"old")
        self.assertTrue((self.out / "02.mp4").exists())
        self.assertIn("01.mp4: interrupted", self.log.getvalue())

    @patch.object(c, "get_video_duration_ms", return_value=1000)
    def test_source_protected(self, probe):
        self.video = self.video.rename(self.root / "01.mp4")
        with self.assertRaises(RuntimeError):
            c.cut_clips(self.video, output_dir=self.root, overwrite=True)
        self.assertEqual(self.video.read_bytes(), b"source")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_real_silent_video(self):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=s=160x120:r=25:d=2", "-c:v", "libx264", str(self.video)], check=True)
        self.config.write_text("0-1\n0.5-1.5|sample")
        c.cut_clips(self.video)
        for name in ("01.mp4", "02 sample.mp4"):
            c.validate_output(self.out / name, 1000)
