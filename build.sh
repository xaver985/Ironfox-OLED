#!/bin/bash
set -euo pipefail

arch=${1:-arm64-v8a}
APKTOOL_VERSION="3.0.3"

if [ -n "${LOCAL_APK:-}" ]; then
  if [[ ! "$LOCAL_APK" -ef latest.apk ]]; then
    cp -- "$LOCAL_APK" latest.apk
  fi
else
  # CI supplies both values from its one release lookup. Resolve only for standalone builds.
  if [[ ! -v BUILD_VERSION && ! -v APK_URL ]]; then
    release=$(python3 "$(dirname "$0")/scripts/release.py" "$arch")
    read -r BUILD_VERSION APK_URL <<< "$release"
  fi
  : "${BUILD_VERSION:?Missing build version}" "${APK_URL:?Missing APK URL}"
  curl -fsSL --retry 3 -o latest.apk -- "$APK_URL"
fi

apk_metadata() {
  local package pattern
  package=$(aapt dump badging "$1" | sed -n '/^package: /p') || return 1
  pattern="^package: name='org\.ironfoxoss\.ironfox' versionCode='([0-9]+)' versionName='([^']+)'"
  if [[ ! $package =~ $pattern ]]; then
    echo "Error: missing or invalid IronFox package metadata in $1" >&2
    return 1
  fi
  echo "${BASH_REMATCH[2]} ${BASH_REMATCH[1]}"
}

original=$(apk_metadata latest.apk)
version=${original% *}
if [[ -v BUILD_VERSION && $version != "$BUILD_VERSION" ]]; then
  echo "Error: expected IronFox $BUILD_VERSION, got $version" >&2
  exit 1
fi
echo "Verified IronFox $version (versionCode ${original##* })"

wget -q "https://github.com/iBotPeaches/Apktool/releases/download/v${APKTOOL_VERSION}/apktool_${APKTOOL_VERSION}.jar" -O apktool.jar

rm -rf patched patched.apk patched_signed.apk
java -jar apktool.jar d -r latest.apk -o patched

# Patch Theme.getTheme(BrowsingMode, isDark, isOled) so dark mode always resolves to Theme.Oled
python3 - <<'EOF'
import re
import sys
from pathlib import Path

root = Path("patched")
smali_dirs = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("smali"))
if not smali_dirs:
    sys.exit("Error: no smali directories found under patched/")

method_sig_re = re.compile(
    r"(^\.method [^\n]*\bgetTheme\(Lorg/mozilla/fenix/browser/browsingmode/BrowsingMode;ZZ\)L([^;]+);.*?^\.end method)",
    re.MULTILINE | re.DOTALL,
)

matches = []
for smali_dir in smali_dirs:
    for path in smali_dir.rglob("*.smali"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "getTheme(Lorg/mozilla/fenix/browser/browsingmode/BrowsingMode;ZZ)" not in text:
            continue
        for m in method_sig_re.finditer(text):
            matches.append((path, m.group(1), m.group(2), m.start(1), m.end(1), text))

if len(matches) != 1:
    sys.exit(f"Error: expected exactly 1 getTheme(BrowsingMode, boolean, boolean) method, found {len(matches)}")

target_path, method_body, theme_type, start, end, full_text = matches[0]

# Find the Theme enum class and resolve the (possibly R8-obfuscated) Dark and Oled field names
enum_rel = Path(*theme_type.split("/")).with_suffix(".smali")
enum_paths = [d / enum_rel for d in smali_dirs if (d / enum_rel).is_file()]
if len(enum_paths) != 1:
    sys.exit(f"Error: expected 1 smali file for enum L{theme_type};, found {len(enum_paths)}")

enum_text = enum_paths[0].read_text(encoding="utf-8")
escaped_type = re.escape(f"L{theme_type};")

def find_enum_field(name: str) -> str:
    pattern = re.compile(
        rf'const-string\s+\w+,\s+"{re.escape(name)}"(?:(?!const-string).)*?sput-object\s+\w+,\s+{escaped_type}->([^:\s]+):{escaped_type}',
        re.DOTALL,
    )
    found = pattern.findall(enum_text)
    if len(found) != 1:
        sys.exit(f"Error: expected 1 enum field for {name!r} in {enum_paths[0]}, found {found}")
    return found[0]

dark_field = find_enum_field("Dark")
oled_field = find_enum_field("Oled")

dark_ref = f"L{theme_type};->{dark_field}:L{theme_type};"
oled_ref = f"L{theme_type};->{oled_field}:L{theme_type};"

dark_count = method_body.count(dark_ref)
oled_count = method_body.count(oled_ref)
if dark_count != 1 or oled_count != 1:
    sys.exit(
        f"Error: unexpected references in {target_path}: "
        f"Dark ({dark_ref})={dark_count}, Oled ({oled_ref})={oled_count}"
    )

patched_method = method_body.replace(dark_ref, oled_ref, 1)
new_text = full_text[:start] + patched_method + full_text[end:]
target_path.write_text(new_text, encoding="utf-8")

print(f"Patched {target_path}: replaced {dark_ref} (Dark) with {oled_ref} (Oled) in getTheme")
EOF

# Recompile the APK
java -jar apktool.jar b patched -o patched.apk

zipalign -p 4 patched.apk patched/aligned.apk
rebuilt=$(apk_metadata patched/aligned.apk)
if [[ $rebuilt != "$original" ]]; then
  echo "Error: APK version changed during rebuild ($original -> $rebuilt)" >&2
  exit 1
fi
mv patched/aligned.apk patched_signed.apk
rm -rf patched patched.apk
