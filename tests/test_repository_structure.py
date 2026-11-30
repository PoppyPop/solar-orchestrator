"""Repository compliance checks for Home Assistant custom component scaffolding."""

from __future__ import annotations

import json
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "custom_components" / "solar_orchestrator" / "manifest.json"
HACS_PATH = REPO_ROOT / "hacs.json"


class TestHomeAssistantScaffold(unittest.TestCase):
    def test_manifest_contains_expected_platinum_basics(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

        self.assertEqual(manifest["domain"], "solar_orchestrator")
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["quality_scale"], "platinum")
        self.assertIn("@PoppyPop", manifest["codeowners"])

    def test_hacs_metadata_declares_domain(self) -> None:
        hacs = json.loads(HACS_PATH.read_text(encoding="utf-8"))

        self.assertIn("solar_orchestrator", hacs["domains"])
        self.assertTrue(hacs["name"])


if __name__ == "__main__":
    unittest.main()
