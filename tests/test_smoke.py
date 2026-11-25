import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from video_subtitle.models import Cue, Style
from video_subtitle.cli import (
    ass_escape,
    clean_text,
    translation_project_slug,
    url_project_source,
    workspace_layout,
)
from video_subtitle.pipeline.segmenter import segment_cues
from video_subtitle.pipeline.validator import subtitle_quality_issues


class PipelineSmokeTests(unittest.TestCase):
    def test_default_style_is_mobile_preset(self):
        style = Style()
        self.assertEqual((style.source_size, style.target_size), (56, 54))
        self.assertEqual((style.margin_l, style.margin_v), (140, 95))

    def test_segmenter_preserves_source_ids(self):
        cues = [
            Cue(1, "00:00:00,000", "00:00:01,000", "First.", [1], "First."),
            Cue(2, "00:00:01,000", "00:00:02,000", "Second.", [2], "Second."),
        ]
        result = segment_cues(cues)
        self.assertEqual([cue.source_indices for cue in result], [[1, 2]])

    def test_validator_flags_overlap_and_number_loss(self):
        cues = [
            Cue(1, "00:00:00,000", "00:00:02,000", "The year is 2023.", [1], "The year is 2023."),
            Cue(2, "00:00:01,500", "00:00:03,000", "Next point.", [2], "Next point."),
        ]
        issues = subtitle_quality_issues(cues, ["The year is 2022.", "Next point."], cues)
        categories = {issue["category"] for issue in issues}
        self.assertIn("overlap", categories)
        self.assertIn("number", categories)

    def test_hard_space_markers_are_not_rendered_as_backslashes(self):
        self.assertEqual(clean_text(r"people's lives,\h\h"), "people's lives,")
        self.assertEqual(ass_escape(r"people's lives,\h"), "people's lives, ")

    def test_workspace_layout_separates_generated_artifacts(self):
        with TemporaryDirectory() as temp_dir:
            layout = workspace_layout(Path(temp_dir) / "project")
            self.assertEqual(layout["intermediate"].name, "intermediate")
            self.assertEqual(layout["review"].name, "review")
            self.assertEqual(layout["output"].name, "output")
            self.assertTrue(layout["logs"].is_dir())

    def test_translation_projects_get_distinct_directory_names(self):
        zh_project = translation_project_slug("video", "en", "zh-CN", "bilingual")
        ja_project = translation_project_slug("video", "en", "ja", "bilingual")
        named_project = translation_project_slug("video", "en", "ja", "bilingual", "my-review")
        self.assertEqual(zh_project, "video__en-zh-CN__bilingual")
        self.assertNotEqual(zh_project, ja_project)
        self.assertEqual(named_project, "my-review")
        self.assertEqual(url_project_source("https://www.youtube.com/watch?v=abc123"), "www.youtube.com_abc123")


if __name__ == "__main__":
    unittest.main()
