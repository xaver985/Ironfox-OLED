# Ironfox-OLED

Automated builds of [IronFox](https://gitlab.com/ironfox-oss/IronFox) for Android with a **true black (OLED) dark theme that also applies when the theme follows your system setting**.

This is a maintained continuation of [ArtikusHG/Ironfox-OLEDDark](https://github.com/ArtikusHG/Ironfox-OLEDDark), which was archived after IronFox added its own OLED theme in v147.

## Why this still exists

Since v147, IronFox has a built-in OLED option, but it only takes effect when you pick the dark theme manually. If the theme is set to **Follow device theme**, IronFox still uses the regular dark grey palette at night, not pure black.

This project patches IronFox's theme selection logic so dark mode always uses IronFox's built-in OLED theme, including when it follows the system theme.

## What gets patched

The build script decompiles the official IronFox APK (code only, leaving resources untouched), patches IronFox's theme resolver in smali, and rebuilds the APK. Nothing else is modified.

- In `Theme.getTheme(BrowsingMode, isDark, isOled)` (located dynamically across R8-obfuscated classes), the dark-mode fallback is redirected from `Theme.Dark` to IronFox's built-in `Theme.Oled`.
- As a result, whenever dark mode is active — including **Follow device theme** at night and **Set by Battery Saver** — IronFox uses its native true-black OLED palette across both View and Compose UI, while keeping light mode during the day and private browsing unchanged.

See [`build.sh`](build.sh) for the exact changes.

## Install

The easiest way to install and stay updated is [Obtainium](https://github.com/ImranR98/Obtainium): add this repository's URL, `https://github.com/xaver985/Ironfox-OLED`, as a new app.

You can also download `patched_signed.apk` manually from the [Releases](https://github.com/xaver985/Ironfox-OLED/releases) page.

Notes:

- Builds are for **arm64-v8a** devices only.
- The APK is signed with this project's own key, not IronFox's. Android won't install it over the official IronFox app, so uninstall IronFox first (export your bookmarks and settings beforehand if you need them).

## How the builds work

The daily workflow (00:00 UTC) and manual runs use a single GitLab release for the version, arm64-v8a APK URL and release notes. For example, IronFox `v162.0.1` maps to GitHub release `162.0.1`. A run skips the build only if GitHub reports a single `patched_signed.apk` on that published release with state `uploaded` and a positive size.

If the APK is missing, empty or stuck in `starter` or `open`, the next run for that version rebuilds, signs and verifies it, then uploads it to the same release. This preserves the published notes and other assets. Invalid or ambiguous asset metadata stops the run before signing.

New releases and repairs run the same offline regression tests as pull requests. If a test fails, the workflow stops before downloading, building, signing or publishing the APK. A complete release skips both dependency installation and testing.

For a new release, the workflow:

1. downloads the matching APK and checks its package ID and `versionName` with `aapt` before decompiling,
2. applies the OLED patch with [Apktool](https://github.com/iBotPeaches/Apktool) and aligns the result,
3. checks that the package ID, `versionName` and `versionCode` survived the rebuild, then signs and verifies the APK,
4. publishes `patched_signed.apk` under the version without the leading `v`, with the upstream change notes.

## Why not build from source?

Building the whole browser from source just to change a few color values would take hours of CI time per release. Patching the official APK is fast and keeps the result as close to upstream as possible.

## Build it yourself

If you'd rather not trust my signing key, fork this repository and add your own secrets:

- `KEYSTORE`: your keystore file, base64-encoded
- `KEYSTORE_PASSPHRASE`: its password

To build locally, install Bash, `curl`, `wget`, Python 3.9+, Java, `aapt` and `zipalign`. Run `./build.sh`, then sign `patched_signed.apk` with `apksigner`. Despite its filename, the local output is unsigned until you sign it.

To use an existing APK, run `LOCAL_APK=/path/to/ironfox.apk ./build.sh`. Set `BUILD_VERSION` to check an expected version as well. For remote builds, supply both `BUILD_VERSION` and `APK_URL` or leave both unset to resolve the latest GitLab release.

Run `python3 -B -m unittest discover -s tests -v` with PyYAML installed. The tests use simulated network responses and Android tools, and run the actual OLED patch against obfuscated smali fixtures. Pull requests also run an unsigned build against upstream.

## Credits

Original project and build script by [ArtikusHG](https://github.com/ArtikusHG), with contributions from the community. Thanks to the [IronFox](https://gitlab.com/ironfox-oss/IronFox) team for the browser itself.

## License

[MIT](LICENSE)
