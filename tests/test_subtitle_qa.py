"""在真实 CLI 与生成流程之间验证 V1.1 质检接口。测试不联网，不处理用户视频。"""
import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from video_subtitle import cli
from video_subtitle.models import Cue, Style
from video_subtitle.qa import validate_file


class SubtitleQATests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "问答 [1] & test"
        self.folder.mkdir()
        self.work = self.folder / "项目"
        self.video = self.folder / "test.mp4"
        self.video.touch()
        self.srt = self.folder / "test.srt"
        self.srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nIt may help 20%.\n", encoding="utf-8")
        self.ass = self.srt.with_suffix(".ass")
        self.cues = [Cue(1, "00:00:01,000", "00:00:04,000", "It may help 20%.")]
        self.args = [self.video, "--srt", self.srt, "--work-dir", self.work]
        self.log = io.StringIO()

    def invoke(self, *args):
        with patch.object(sys, "argv", ["video-subtitle", *map(str, args)]), \
                redirect_stdout(self.log), redirect_stderr(self.log), \
                patch.object(cli, "http_json", side_effect=AssertionError("unexpected network")), \
                patch.object(cli, "run_checked", side_effect=AssertionError("unexpected subprocess")):
            try:
                cli.main()
            except SystemExit as exc:
                return exc.code
        return 0

    def read(self, name):
        return json.loads((self.work / name).read_text(encoding="utf-8"))

    def test_existing_srt_keeps_input_and_manifest(self):
        original = self.srt.read_bytes()
        self.work.mkdir()
        manifest = self.work / "manifest.json"
        manifest.write_text("keep", encoding="utf-8")
        status = self.invoke("--validate", self.srt, "--mode", "bilingual", "--output-dir", self.work)
        self.assertEqual(status, 1)
        self.assertEqual(self.srt.read_bytes(), original)
        self.assertEqual(manifest.read_text(encoding="utf-8"), "keep")
        self.assertEqual(self.read("test_qa.json")["statistics"]["rule_hits"], {"PAIR_002": 1})
        self.assertTrue((self.work / "test_qa.csv").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_config_precedence_strict_and_dry_run(self):
        cfg = self.folder / "阈值.json"
        cfg.write_text('{"min_duration_ms": 4000}', encoding="utf-8-sig")
        args = ["--qa", self.srt, "--qa-config", cfg, "--strict", "--dry-run"]
        self.assertEqual(self.invoke(*args), 1)
        self.assertEqual(self.invoke(*args, "--min-duration-ms", 3000), 0)
        self.assertFalse(list(self.folder.glob("*_qa.*")))

    def test_batch_errors_are_isolated(self):
        self.ass.write_text(cli.build_ass(self.cues, ["可能有20%的帮助。"], "bilingual", Style(), "en", "zh"),
                            encoding="utf-8-sig")
        (self.folder / "bad.srt").write_bytes(b"\xff")
        result = self.invoke("--validate", self.folder, "--batch", "--format", "json", "--output-dir", self.work)
        self.assertEqual(result, 2)
        self.assertEqual(self.read("test.ass_qa.json")["summary"]["warning_count"], 0)
        self.assertEqual(self.read("test.srt_qa.json")["statistics"]["mode"], "source")
        self.assertFalse(list(self.work.glob("*.csv")))

    def test_invalid_config_before_translation(self):
        self.assertEqual(self.invoke(*self.args, "--qa-config", self.folder / "none.json"), 2)
        self.assertFalse(self.work.exists())

    def test_conflicting_modes(self):
        for other in (["--clip", self.video], ["--validate-srt", self.srt], ["--encode-hard", self.video],
                      ["--interactive"], [self.video]):
            self.assertEqual(self.invoke("--validate", self.srt, *other), 2)
        self.assertEqual(self.invoke(*self.args, "--batch"), 2)

    def test_legacy_validate_srt(self):
        self.srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nHello\n你好\n", encoding="utf-8")
        self.assertEqual(self.invoke("--validate-srt", self.srt), 0)
        self.assertTrue((self.folder / "review/qa.json").is_file())
        self.assertTrue((self.folder / "review/review_required.csv").is_file())

    def test_generated_bilingual_ass_and_srt(self):
        with patch.object(cli, "translate_batch", return_value=["有帮助，比例25%。"]):
            status = self.invoke(*self.args, "--provider", "ollama", "--strict")
        self.assertEqual(status, 1, self.log.getvalue())
        manifest = self.read("manifest.json")
        qa = manifest["config"]["subtitle_qa"]
        self.assertEqual(qa["version"], "1.1")
        self.assertEqual(set(qa["results"]), {"srt", "ass"})
        self.assertEqual(self.read("review/qa.json")["config"]["subtitle_qa"], qa)
        self.assertTrue((self.work / "review/review_required.csv").is_file())
        for kind in ("srt", "ass"):
            for ext in ("json", "csv"):
                path = manifest["artifacts"][f"subtitle_qa_{kind}_{ext}"]
                self.assertTrue((self.work / path).is_file())
            data = self.read(f"review/subtitle_qa/bilingual.{kind}_qa.json")
            self.assertEqual(data["statistics"]["rule_hits"], {"NUM_003": 1, "SEM_002": 1})
        self.assertFalse((self.work / "output/hard_subtitle.mp4").exists())

    def test_auto_check_preserves_default_review_exit(self):
        with patch.object(cli, "translate_batch", return_value=["有帮助，比例25%。"]):
            self.assertEqual(self.invoke(*self.args, "--provider", "ollama", "--format", "json"), 0)
        self.assertEqual(len(list((self.work / "review/subtitle_qa").glob("*.json"))), 2)
        self.assertFalse(list((self.work / "review/subtitle_qa").glob("*.csv")))

    def test_target_only_respects_inline_reset(self):
        with patch.object(cli, "translate_batch", return_value=["可能有20%的帮助。"]):
            status = self.invoke(*self.args, "--provider", "ollama", "--subtitle-mode", "target", "--strict")
        self.assertEqual(status, 0, self.log.getvalue())
        report = validate_file(self.work / "output/bilingual.ass")
        self.assertEqual(report.statistics["mode"], "target")
        self.assertEqual(report.statistics["source_count"], 0)
        self.assertEqual(report.statistics["target_count"], 1)

    def test_source_only(self):
        self.assertEqual(self.invoke(*self.args, "--subtitle-mode", "source", "--strict"), 0)
        self.assertEqual(self.read("review/subtitle_qa/bilingual.ass_qa.json")["issues"], [])

    def test_other_languages_keep_legacy_checks(self):
        result = self.invoke(*self.args, "--subtitle-mode", "source", "--source-lang", "ja")
        self.assertEqual(result, 0)
        self.assertIn("skipped", self.read("manifest.json")["config"]["subtitle_qa"])
        self.assertFalse((self.work / "review/subtitle_qa").exists())

    def test_inline_overrides_still_warn(self):
        text = cli.build_ass(self.cues, ["可能有20%的帮助。"], "bilingual", Style(), "en", "zh")
        self.ass.write_text(text.replace("It may", r"{\pos(12,23)}It may"), encoding="utf-8-sig")
        self.assertIn("STYLE_006", validate_file(self.ass).statistics["rule_hits"])

    def test_dual_dialogue_timing_and_semantics(self):
        header = cli.build_ass([], [], "bilingual", Style(), "en", "zh").replace("140,140,95,1", "140,140,165,1", 1)
        self.ass.write_text(header +
                            "Dialogue: 0,0:00:01.00,0:00:04.00,Source,,0,0,0,,It may help 20%.\n"
                            "Dialogue: 0,0:00:01.01,0:00:04.00,Target,,0,0,0,,有帮助，比例25%。\n",
                            encoding="utf-8-sig")
        report = validate_file(self.ass)
        self.assertEqual(report.statistics["rule_hits"], {"PAIR_003": 1, "NUM_003": 1, "SEM_002": 1})
        self.assertEqual(report.total_groups, 1)


if __name__ == "__main__":
    unittest.main()
