"""Keep the workflow connected to the release check and the Obtainium feed."""

import unittest
from pathlib import Path

import yaml


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
OFFLINE_TESTS = "/usr/bin/python3 -B -m unittest discover -s tests -v"


def build_steps(filename):
    source = (WORKFLOWS / filename).read_text()
    return yaml.load(source, Loader=yaml.BaseLoader)["jobs"]["build"]["steps"]


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.steps = build_steps("build.yml")

    def test_skip_gates_every_step_after_check(self):
        check = next(i for i, step in enumerate(self.steps) if step.get("id") == "release")
        self.assertEqual(self.steps[check]["run"], "python3 scripts/release.py --github")
        for step in self.steps[:check]:
            self.assertTrue(step["uses"].startswith("actions/checkout@"))
        for step in self.steps[check + 1:]:
            self.assertEqual(step.get("if"), "steps.release.outputs.should_build == 'true'", step)

    def test_offline_suite_gates_both_builds(self):
        for name, steps in (("release", self.steps), ("PR", build_steps("pr-build.yml"))):
            with self.subTest(workflow=name):
                commands = [step.get("run", "").strip() for step in steps]
                self.assertEqual(commands.count(OFFLINE_TESTS), 1)
                tests = commands.index(OFFLINE_TESTS)
                self.assertLess(tests, commands.index("./build.sh"))
                self.assertTrue(any(
                    "apt-get install" in line and "python3-yaml" in line.split()
                    for command in commands[:tests] for line in command.splitlines()
                ), "Install python3-yaml before running the offline tests")
                self.assertEqual(steps[tests].get("continue-on-error", "false"), "false")
                if name == "PR":
                    self.assertNotIn("if", steps[tests])

    def test_build_and_publish_use_the_same_version(self):
        build = next(step for step in self.steps if step.get("run") == "./build.sh")
        publish = self.steps[-1]["with"]
        self.assertEqual(build["env"]["BUILD_VERSION"], "${{ steps.release.outputs.version }}")
        self.assertEqual(build["env"]["APK_URL"], "${{ steps.release.outputs.apk_url }}")
        self.assertEqual(publish["tag_name"], build["env"]["BUILD_VERSION"])
        self.assertEqual(publish["files"], "patched_signed.apk")
        self.assertEqual(publish["body_path"], "${{ steps.release.outputs.notes_path }}")
        self.assertEqual(publish["overwrite_files"], "true")
        self.assertEqual(publish["fail_on_unmatched_files"], "true")

    def test_recovery_uses_the_same_verified_signed_apk(self):
        sign = self.steps[-2]
        self.assertIn("apksigner sign ", sign["run"])
        self.assertIn("--ks-pass env:KEYSTORE_PASSPHRASE patched_signed.apk", sign["run"])
        self.assertIn("apksigner verify patched_signed.apk", sign["run"])
        self.assertTrue(self.steps[-1]["uses"].startswith("softprops/action-gh-release@"))

    def test_pr_build_never_uses_release_secrets(self):
        source = (WORKFLOWS / "pr-build.yml").read_text()
        pr = yaml.load(source, Loader=yaml.BaseLoader)
        self.assertEqual(pr["permissions"], {"contents": "read"})
        self.assertNotIn("secrets.", source)
        self.assertNotIn("action-gh-release", source)
