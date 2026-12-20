"""Exercise build.sh and its real smali patch with offline Android tool doubles."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


BUILD = Path(__file__).resolve().parents[1] / "build.sh"
URL = "https://releases.ironfoxoss.org/ironfox/releases/162.0.1/arm64-v8a/ironfox-162.0.1-arm64-v8a.apk"
BADGING = (
    "package: name='org.ironfoxoss.ironfox' versionCode='123' "
    "versionName='162.0.1' platformBuildVersionName='16'"
)
RESOLVER = """\
.method public getTheme(Lorg/mozilla/fenix/browser/browsingmode/BrowsingMode;ZZ)Lx/T;
    sget-object v0, Lx/T;->a:Lx/T;
    sget-object v1, Lx/T;->b:Lx/T;
.end method
.method public other()Lx/T;
    sget-object v0, Lx/T;->a:Lx/T;
.end method
"""
ENUM = """\
    const-string v0, "Dark"
    sput-object v1, Lx/T;->a:Lx/T;
    const-string v0, "Oled"
    sput-object v1, Lx/T;->b:Lx/T;
"""

# The fake APK files carry the badging text that aapt would report.
DOWNLOAD = """
for arg in "$@"; do
    case "$arg" in
        "$EXPECTED_URL") cp input.apk latest.apk; exit 0 ;;
        https://github.com/iBotPeaches/Apktool/*/apktool_3.0.3.jar) touch apktool.jar; exit 0 ;;
    esac
done
exit 1
"""
TOOLS = {
    "curl": DOWNLOAD,
    "wget": DOWNLOAD,
    "aapt": '[[ "$1 $2" == "dump badging" ]]; cat "$3"; exit "${AAPT_STATUS:-0}"',
    "java": """
case "$3" in
    d) cp -r fixture patched ;;
    b) cp patched/smali/R.smali result.smali; cp rebuilt.apk patched.apk ;;
    *) exit 1 ;;
esac
""",
    "zipalign": 'cp "$3" "$4"',
}


class BuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name, script in TOOLS.items():
            tool = self.root / name
            tool.write_text('#!/bin/bash\nset -eu\necho "${0##*/} $*" >> calls\n' + script)
            tool.chmod(0o755)
        for path, contents in [("smali/R.smali", RESOLVER), ("smali_classes2/x/T.smali", ENUM)]:
            file = self.root / "fixture" / path
            file.parent.mkdir(parents=True)
            file.write_text(contents)
        self.calls = self.root / "calls"

    def build(self, source=BADGING, rebuilt=BADGING, **env):
        self.calls.write_text("")
        (self.root / "input.apk").write_text(source + "\n")
        (self.root / "rebuilt.apk").write_text(rebuilt + "\n")
        return subprocess.run(
            ["bash", str(BUILD)], cwd=self.root, text=True, capture_output=True,
            env={"PATH": f"{self.root}:{os.environ['PATH']}", "EXPECTED_URL": URL, **env},
        )

    def test_pinned_download_and_obfuscated_oled_patch(self):
        result = self.build(BUILD_VERSION="162.0.1", APK_URL=URL)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertEqual(calls.count(URL), 1)
        self.assertNotIn("gitlab.com", calls)
        self.assertNotIn("fdroid", calls)
        expected = RESOLVER.replace("->a:", "->b:", 1)
        self.assertEqual((self.root / "result.smali").read_text(), expected)
        self.assertTrue((self.root / "patched_signed.apk").is_file())

    def test_correct_url_but_wrong_downloaded_version(self):
        result = self.build(BADGING.replace("162.0.1", "162.0"), BUILD_VERSION="162.0.1", APK_URL=URL)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("aapt dump badging", self.calls.read_text())
        self.assertNotIn("java ", self.calls.read_text())

    def test_ambiguous_theme_resolver_stops_rebuild(self):
        (self.root / "fixture/smali/Other.smali").write_text(RESOLVER)
        result = self.build(LOCAL_APK="input.apk")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected exactly 1 getTheme", result.stderr)
        self.assertNotIn("java -jar apktool.jar b ", self.calls.read_text())

    def test_incomplete_pin_does_not_fall_back_to_latest(self):
        for env in [{"BUILD_VERSION": "162.0.1"}, {"APK_URL": URL}, {"BUILD_VERSION": "", "APK_URL": ""}]:
            with self.subTest(env=env):
                result = self.build(**env)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.calls.read_text(), "")

    def test_local_apk_without_version(self):
        result = self.build(LOCAL_APK="input.apk")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(URL, self.calls.read_text())

    def test_invalid_input_fails_before_decode(self):
        for source, status in [
            (BADGING.replace("162.0.1", "162.0"), "0"),
            (BADGING.replace("org.ironfoxoss.ironfox", "other.app"), "0"),
            (BADGING.replace("versionName='162.0.1'", ""), "0"),
            (BADGING.replace("versionCode='123'", ""), "0"),
            (BADGING, "1"),
        ]:
            with self.subTest(source=source, status=status):
                result = self.build(
                    source, LOCAL_APK="input.apk", BUILD_VERSION="162.0.1", AAPT_STATUS=status,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("aapt dump badging", self.calls.read_text())
                self.assertNotIn("java ", self.calls.read_text())

    def test_rebuilt_apk_must_keep_both_version_fields(self):
        for rebuilt in [BADGING.replace("162.0.1", "162.0"), BADGING.replace("123", "124")]:
            with self.subTest(rebuilt=rebuilt):
                result = self.build(rebuilt=rebuilt, LOCAL_APK="input.apk")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("java -jar apktool.jar b ", self.calls.read_text())
                self.assertFalse((self.root / "patched_signed.apk").exists())
