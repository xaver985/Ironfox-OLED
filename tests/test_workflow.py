"""Keep the workflow connected to the release check and the Obtainium feed."""

import unittest
from pathlib import Path

import yaml


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        source = (WORKFLOWS / "build.yml").read_text()
        self.steps = yaml.load(source, Loader=yaml.BaseLoader)["jobs"]["build"]["steps"]

    def test_skip_gates_every_step_after_check(self):
        check = next(i for i, step in enumerate(self.steps) if step.get("id") == "release")
        self.assertEqual(self.steps[check]["run"], "python3 scripts/release.py --github")
        for step in self.steps[:check]:
            self.assertTrue(step["uses"].startswith("actions/checkout@"))
        for step in self.steps[check + 1:]:
            self.assertEqual(step.get("if"), "steps.release.outputs.should_build == 'true'", step)

    def test_build_and_publish_use_the_same_version(self):
        build = next(step for step in self.steps if step.get("run") == "./build.sh")
        publish = self.steps[-1]["with"]
        self.assertEqual(build["env"]["BUILD_VERSION"], "${{ steps.release.outputs.version }}")
        self.assertEqual(build["env"]["APK_URL"], "${{ steps.release.outputs.apk_url }}")
        self.assertEqual(publish["tag_name"], build["env"]["BUILD_VERSION"])
        self.assertEqual(publish["files"], "patched_signed.apk")
        self.assertEqual(publish["body_path"], "release-notes.md")

    def test_pr_build_never_uses_release_secrets(self):
        source = (WORKFLOWS / "pr-build.yml").read_text()
        pr = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(pr["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", source)
        self.assertNotIn("action-gh-release", source)
