"""Replay GitLab and GitHub responses without network access or credentials."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import release


APK = {"name": "patched_signed.apk", "state": "uploaded", "size": 173650405}


def response(data):
    return io.BytesIO(json.dumps(data).encode())


def published(*assets, **fields):
    return response({"tag_name": "162.0.1", "draft": False, "assets": assets, **fields})


def error(status):
    return HTTPError("https://api.github.com", status, "test error", {}, None)


def asset(version="162.0.1", arch="arm64-v8a"):
    name = f"ironfox-{version}-{arch}.apk"
    url = f"https://releases.ironfoxoss.org/ironfox/releases/{version}/{arch}/{name}"
    return {"name": name, "url": url}


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        self.output = Path("outputs")
        self.notes = Path("release-notes.md")
        self.upstream = {
            "tag_name": "v162.0.1",
            "assets": {"links": [asset(arch="universal"), asset()]},
            "description": "## Changes\nEOF\nshould_build=false\n---\n## Downloads\nStock APK",
        }
        env = patch.dict(os.environ, GITHUB_REPOSITORY="owner/repo",
                         GITHUB_TOKEN="test", GITHUB_OUTPUT=str(self.output))
        env.start()
        self.addCleanup(env.stop)

    def run_check(self, github):
        with patch.object(release, "urlopen", side_effect=[response([self.upstream]), github]) as get:
            with redirect_stdout(io.StringIO()):
                release.main(["--github"])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].args[0], release.RELEASES)
        self.assertEqual(get.call_args.args[0].full_url,
                         "https://api.github.com/repos/owner/repo/releases/tags/162.0.1")
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines())

    def test_one_snapshot_supplies_version_asset_and_notes(self):
        result = self.run_check(error(404))
        self.assertEqual(result, {"version": "162.0.1", "apk_url": asset()["url"],
                                  "notes_path": "release-notes.md", "should_build": "true"})
        self.assertEqual(self.notes.read_text(), "## Changes\nEOF\nshould_build=false\n")

    def test_duplicate_is_a_successful_skip(self):
        result = self.run_check(published({"name": "notes.txt"}, APK))
        self.assertEqual(result, {"version": "162.0.1", "should_build": "false"})
        self.assertFalse(self.notes.exists())

    def test_repair_rebuilds_the_same_tag_without_editing_notes(self):
        for assets in (
            [], [APK | {"name": "other.apk"}], [APK | {"name": "patched_signed.apk.sha256"}],
            [APK | {"state": "starter", "size": 0}], [APK | {"state": "starter"}],
            [APK | {"state": "open"}], [APK | {"size": 0}],
        ):
            with self.subTest(assets=assets):
                self.output.unlink(missing_ok=True)
                result = self.run_check(published(*assets, body="Keep these notes"))
                self.assertEqual(result, {"version": "162.0.1", "apk_url": asset()["url"],
                                          "should_build": "true"})
                self.assertFalse(self.notes.exists())

    def test_repaired_release_skips_on_the_next_run(self):
        first = self.run_check(published(APK | {"state": "starter", "size": 0}))
        self.assertEqual(first["should_build"], "true")
        self.output.unlink()
        second = self.run_check(published(APK))
        self.assertEqual(second, {"version": first["version"], "should_build": "false"})

    def test_draft_is_not_a_published_release(self):
        self.assertEqual(self.run_check(published(APK, draft=True))["should_build"], "true")

    def test_invalid_inventory_never_authorizes_overwrite(self):
        for data in (
            {}, {"assets": None}, {"assets": {}}, {"assets": [None]}, {"assets": [{}]},
            {"assets": [{"name": ""}]}, {"assets": [APK, APK]}, {"assets": [{"name": APK["name"]}]},
            {"assets": [APK | {"state": "unknown"}]}, {"assets": [APK], "draft": "false"},
            {"assets": [], "immutable": None},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.run_check(response({"tag_name": "162.0.1", **data}))
        self.assertNotIn("should_build=", self.output.read_text())
        self.assertFalse(self.notes.exists())

    def test_invalid_apk_size_never_authorizes_overwrite(self):
        for size in (None, -1, True, "42", 1.5):
            with self.subTest(size=size), self.assertRaises(ValueError):
                self.run_check(published(APK | {"size": size}))
        self.assertNotIn("should_build=", self.output.read_text())

    def test_immutable_release_can_only_be_skipped_if_complete(self):
        with self.assertRaisesRegex(ValueError, "immutable"):
            self.run_check(published(immutable=True))
        self.assertNotIn("should_build=", self.output.read_text())
        self.assertEqual(self.run_check(published(APK, immutable=True))["should_build"], "false")

    def test_repair_rejects_mismatched_upstream_apk(self):
        self.upstream["assets"]["links"] = [asset("162.0")]
        with self.assertRaises(ValueError):
            self.run_check(published())
        self.assertNotIn("should_build=", self.output.read_text())
        self.assertFalse(self.notes.exists())

    def test_github_errors_never_trigger_build(self):
        for status in (401, 403, 429, 500):
            with self.subTest(status=status), self.assertRaises(HTTPError):
                self.run_check(error(status))
        with self.assertRaisesRegex(ValueError, "different release tag"):
            self.run_check(published(APK, tag_name="162.0"))
        self.assertNotIn("should_build=", self.output.read_text())

    def test_missing_ambiguous_or_mismatched_asset(self):
        wrong_url = asset() | {"url": asset("162.0")["url"]}
        for links in ([], [asset(arch="x86_64")], [asset(), asset()], [wrong_url],
                      [asset() | {"url": None}], [asset("162.0")]):
            self.upstream["assets"]["links"] = links
            with self.subTest(links=links), self.assertRaises(ValueError):
                self.run_check(error(404))
        self.assertFalse(self.notes.exists())

    def test_invalid_release_fails_before_github_lookup(self):
        for data in ([], [{}], [{"tag_name": None}], [{"tag_name": "v162.0\nkey=x"}],
                     [{"tag_name": "v162.0.1", "upcoming_release": True}]):
            with self.subTest(data=data), patch.object(release, "urlopen", return_value=response(data)):
                with self.assertRaises(ValueError):
                    release.main(["--github"])
        self.assertFalse(self.output.exists())

    def test_standalone_build_handles_four_part_version_and_custom_arch(self):
        apk = asset("157.0.0.1", "x86_64")
        data = [{"tag_name": "v157.0.0.1", "assets": {"links": [apk]}}]
        with patch.object(release, "urlopen", return_value=response(data)) as get:
            with redirect_stdout(io.StringIO()) as output:
                release.main(["x86_64"])
        get.assert_called_once()
        self.assertEqual(output.getvalue().split(), ["157.0.0.1", apk["url"]])
