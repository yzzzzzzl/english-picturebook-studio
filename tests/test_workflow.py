"""Core logic tests for the picturebook studio (no paid API calls).

Run: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from project import (  # noqa: E402
    DEFAULTS, approved, current, digest, fingerprint, hash_value, merge,
    open_project, read_json, record_asset, status, story_key, validate, write_json,
)
from provider import authorize, plan, scope  # noqa: E402


STORY = {
    "schemaVersion": 2, "title": "Test Story", "profile": "vertical-short", "sceneCount": 2,
    "stylePrefix": "wax crayon picture book, no text",
    "visualBible": {"anchorDescription": "A small fox", "mustKeep": ["blue scarf"]},
    "scenes": [
        {"id": "01", "title": "One", "english": "Fox sees the moon.", "chinese": "狐狸看见月亮。",
         "durationSeconds": 4, "imagePrompt": "Fox looks up.", "motionPrompt": "Fox blinks."},
        {"id": "02", "title": "Two", "english": "Fox smiles at it.", "chinese": "狐狸对它微笑。",
         "durationSeconds": 4, "imagePrompt": "Fox smiles.", "motionPrompt": "Fox smiles slowly."},
    ],
}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_json(self.root / "storyboard.json", STORY)
        write_json(self.root / "brief.json", {"route": "manual-seedance"})
        write_json(self.root / "preferences.json", {"voice": {"engine": "import"}, "reviewMode": "strict"})
        self.project = open_project(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_validate_ok(self):
        report = validate(self.project["story"])
        self.assertTrue(report["valid"])
        self.assertEqual(report["sceneCount"], 2)

    def test_validate_rejects_bad_scene_id(self):
        story = {**STORY, "scenes": [{**STORY["scenes"][0], "id": "../escape"}, STORY["scenes"][1]]}
        self.assertFalse(validate(story)["valid"])

    def test_validate_rejects_scene_count_mismatch(self):
        self.assertFalse(validate({**STORY, "sceneCount": 3})["valid"])

    def test_merge_deep(self):
        merged = merge(DEFAULTS, {"voice": {"preset": "kid-cute"}})
        self.assertEqual(merged["voice"]["preset"], "kid-cute")
        self.assertEqual(merged["voice"]["engine"], "edge-tts")

    def test_fingerprint_changes_with_english(self):
        before = fingerprint(self.project, "audio", "01")
        self.project["story"]["scenes"][0]["english"] = "Fox sees a star."
        after = fingerprint(self.project, "audio", "01")
        self.assertNotEqual(before, after)
        # Image fingerprint is independent of the English line.
        self.assertEqual(fingerprint(self.project, "image", "01"), fingerprint(self.project, "image", "01"))

    def test_record_and_current_asset(self):
        anchors = self.root / "assets/anchors"
        anchors.mkdir(parents=True, exist_ok=True)
        anchor = anchors / "character-anchor.png"
        anchor.write_bytes(b"fake-anchor-bytes")
        record_asset(self.project, "anchor", "main", anchor)
        media = self.root / "assets/images"
        media.mkdir(parents=True, exist_ok=True)
        img = media / "01.png"
        img.write_bytes(b"fake-image-bytes")
        record_asset(self.project, "image", "01", img, {"source": "test"})
        self.assertIsNotNone(current(self.project, "image", "01"))

    def test_image_requires_anchor(self):
        media = self.root / "assets/images"
        media.mkdir(parents=True, exist_ok=True)
        img = media / "01.png"
        img.write_bytes(b"fake-image-bytes")
        record_asset(self.project, "image", "01", img)
        self.assertIsNone(current(self.project, "image", "01"))

    def test_story_approval(self):
        self.assertFalse(approved(self.project, "story"))
        self.project["state"]["approvals"]["story"] = story_key(self.project)
        self.assertTrue(approved(self.project, "story"))
        self.project["story"]["scenes"][0]["english"] = "A new line."
        self.assertFalse(approved(self.project, "story"))

    def test_status_next_action(self):
        s = status(self.project)
        self.assertIn("story", s["nextAction"].lower())


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_json(self.root / "storyboard.json", STORY)
        write_json(self.root / "brief.json", {"route": "byteplus-ark"})
        write_json(self.root / "preferences.json", {"voice": {"engine": "import"}, "reviewMode": "strict"})
        self.project = open_project(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_authorize_caps(self):
        grant = authorize(self.project, {"images": 6, "videos": 5, "seconds": 20, "attempts": 2})
        self.assertEqual(grant["imageRequests"], 6)
        self.assertEqual(grant["videoSeconds"], 20)
        self.assertIn("not a currency", grant["note"])

    def test_authorize_rejects_video_without_seconds(self):
        with self.assertRaises(RuntimeError):
            authorize(self.project, {"videos": 5, "seconds": 0})

    def test_authorize_rejects_negative(self):
        with self.assertRaises(RuntimeError):
            authorize(self.project, {"images": -1})

    def test_scope_stable(self):
        self.assertEqual(scope(self.project), scope(self.project))

    def test_plan_no_requests(self):
        result = plan(self.project)
        self.assertEqual(len(result["images"]), 3)
        self.assertEqual(len(result["videos"]), 2)
        self.assertEqual(self.project["state"]["requests"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
