#!/bin/bash
set -euo pipefail
umask 022
app_name="Local Agent"
app_executable="LocalAgent"
app_identifier="local.agent.desktop"
app_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
desktop_root="$app_root/desktop"
build_parent="$desktop_root/build"
install_parent="$HOME/Applications"
installed_app="$install_parent/$app_name.app"
icon_input="${LOCAL_AGENT_ICON:-}"
signing_identity="${LOCAL_AGENT_SIGN_IDENTITY:--}"
install_stage=""
previous_app=""
fail() { printf 'Fehler: %s\n' "$*" >&2; exit 1; }
cleanup() {
    result=$?
    trap - EXIT
    if [[ "$result" -ne 0 && -n "$previous_app" && -d "$previous_app" && ! -e "$installed_app" ]]; then
        /bin/mv "$previous_app" "$installed_app" || printf 'Vorherige App: %s\n' "$previous_app" >&2
    fi
    if [[ -n "$install_stage" && -d "$install_stage" ]]; then /bin/rm -rf -- "$install_stage"; fi
    exit "$result"
}
trap cleanup EXIT
check_destination() {
    [[ ! -L "$installed_app" ]] || fail "Installationsziel ist eine symbolische Verknüpfung."
    if [[ -e "$installed_app" ]]; then
        [[ -d "$installed_app" ]] || fail "Installationsziel ist kein App-Bündel."
        existing_identifier="$(/usr/bin/plutil -extract CFBundleIdentifier raw -o - "$installed_app/Contents/Info.plist" 2>/dev/null)" || fail "Vorhandene App konnte nicht geprüft werden."
        [[ "$existing_identifier" == "$app_identifier" ]] || fail "Am Ziel liegt eine andere App."
        if /usr/sbin/lsof -t "$installed_app/Contents/MacOS/$app_executable" >/dev/null 2>&1; then
            fail "Bitte Local Agent über das App-Menü beenden und erneut bauen."
        fi
    fi
}
[[ "$(/usr/bin/uname -s)" == Darwin ]] || fail "macOS erforderlich."
[[ "$(/usr/bin/uname -m)" == arm64 ]] || fail "Apple Silicon erforderlich."
/usr/bin/xcrun --find swiftc >/dev/null 2>&1 || fail "Xcode/Swift fehlt."
for required_file in "$desktop_root/Info.plist" "$desktop_root/Resources/apple.css" "$desktop_root/Tools/RenderIcon.swift" "$desktop_root/Tools/DocumentTool.swift" "$app_root/scripts/desktop_control.py" "$app_root/scripts/run_tests.py" "$app_root/scripts/document_worker.py" "$app_root/config/document-parser.sb" "$app_root/config/pdf-document.sb" "$app_root/config/codex-diagnostics.sb" "$app_root/config/repomap-worker.sb" "$app_root/scripts/repomap_worker.py" "$app_root/scripts/local_agent/public_web.py" "$app_root/scripts/local_agent/web_sources.py" "$app_root/scripts/local_agent/web_text.py" "$app_root/scripts/local_agent/web_parse.py" "$app_root/scripts/web_text_worker.py" "$app_root/config/web-parser.sb" "$app_root/scripts/local_agent/coding_context.py" "$app_root/scripts/local_agent/test_dependencies.py" "$app_root/scripts/local_agent/javascript_profile.py" "$app_root/scripts/local_agent/javascript_tests.py" "$app_root/scripts/javascript_test_runner.mjs" "$app_root/config/javascript-tests.sb" "$app_root/scripts/local_agent/focused_coding.py" "$app_root/scripts/local_agent/coding_sequence.py" "$app_root/scripts/local_agent/typescript_profile.py" "$app_root/scripts/local_agent/typescript_tests.py" "$app_root/scripts/typescript_worker.mjs" "$app_root/scripts/typescript_test_runner.mjs" "$app_root/config/typescript-tests.sb" "$app_root/scripts/local_agent/checked_typescript.py" "$app_root/scripts/local_agent/typechecker.py" "$app_root/scripts/typescript_check_worker.cjs" "$app_root/config/typescript-check.sb" "$app_root/config/typescript-checker.lock.json" "$app_root/scripts/local_agent/typescript_build.py" "$app_root/scripts/typescript_build_worker.cjs" "$app_root/scripts/local_agent/typescript_modules.py" "$app_root/scripts/typescript_modules_worker.cjs" "$app_root/scripts/local_agent/practice.py" "$app_root/examples/typescript-modules/scale.mts" "$app_root/examples/typescript-modules/score.mts" "$app_root/examples/typescript-modules/scale.test.mts" "$app_root/examples/typescript-modules/score.test.mts" "$app_root/examples/typescript-modules/math.mts" "$app_root/examples/typescript-modules/bonus.mts"; do
    [[ -r "$required_file" ]] || fail "Quelldatei fehlt: $required_file"
done
shopt -s nullglob
swift_sources=("$desktop_root/Sources/"*.swift)
[[ "${#swift_sources[@]}" -gt 0 ]] || fail "Swift-Quellen fehlen."
if [[ -n "$icon_input" ]]; then
    [[ "$icon_input" == /* && -r "$icon_input" ]] || fail "LOCAL_AGENT_ICON benötigt einen lesbaren absoluten Dateipfad."
    case "$icon_input" in *.png|*.PNG|*.icns|*.ICNS) ;; *) fail "PNG oder ICNS erforderlich." ;; esac
fi
/bin/mkdir -p "$build_parent" "$install_parent"
if [[ "${LOCAL_AGENT_BUILD_ONLY:-0}" != 1 ]]; then check_destination; fi
build_run="$(/usr/bin/mktemp -d "$build_parent/.run.XXXXXX")"
app_bundle="$build_run/$app_name.app"
bundle_resources="$app_bundle/Contents/Resources"
bundle_macos="$app_bundle/Contents/MacOS"
sdk_path="$(/usr/bin/xcrun --sdk macosx --show-sdk-path)"
/bin/mkdir -p "$bundle_resources" "$bundle_macos"
/usr/bin/ditto "$desktop_root/Resources" "$bundle_resources"
/bin/cp "$desktop_root/Info.plist" "$app_bundle/Contents/Info.plist"
plist="$app_bundle/Contents/Info.plist"
/usr/bin/plutil -replace CFBundleIdentifier -string "$app_identifier" "$plist"
/usr/bin/plutil -replace CFBundleName -string "$app_name" "$plist"
/usr/bin/plutil -replace CFBundleDisplayName -string "$app_name" "$plist"
/usr/bin/plutil -replace CFBundleExecutable -string "$app_executable" "$plist"
/usr/bin/plutil -replace CFBundleIconFile -string AppIcon "$plist"
/usr/bin/plutil -replace LSMinimumSystemVersion -string 14.0 "$plist"
/usr/bin/plutil -replace BackendRoot -string "$app_root" "$plist"
/usr/bin/plutil -lint "$plist"
printf 'Baue native Apple-Silicon-App …\n'
/usr/bin/xcrun swiftc -swift-version 6 -O -whole-module-optimization -parse-as-library \
    -target arm64-apple-macosx14.0 -sdk "$sdk_path" \
    -module-cache-path "$build_run/module-cache" \
    -framework SwiftUI -framework AppKit -framework WebKit -framework UserNotifications \
    "${swift_sources[@]}" -o "$bundle_macos/$app_executable"
/usr/bin/xcrun swiftc -swift-version 6 -O -parse-as-library \
    -target arm64-apple-macosx14.0 -sdk "$sdk_path" \
    -module-cache-path "$build_run/module-cache" \
    -framework AppKit -framework PDFKit -framework Vision -framework CoreText \
    "$desktop_root/Tools/DocumentTool.swift" -o "$bundle_macos/DocumentTool"
/usr/bin/codesign --force --sign "$signing_identity" --timestamp=none --options runtime "$bundle_macos/DocumentTool"
case "$icon_input" in
    *.icns|*.ICNS)
        /usr/bin/iconutil -c iconset "$icon_input" -o "$build_run/input.iconset"
        /bin/cp "$icon_input" "$bundle_resources/AppIcon.icns"
        ;;
    *)
        /usr/bin/xcrun swiftc -swift-version 6 -O -parse-as-library \
            -target arm64-apple-macosx14.0 -sdk "$sdk_path" \
            -module-cache-path "$build_run/module-cache" -framework AppKit \
            "$desktop_root/Tools/RenderIcon.swift" -o "$build_run/render-icon"
        icon_png="$build_run/icon.png"
        if [[ -n "$icon_input" ]]; then "$build_run/render-icon" "$icon_png" "$icon_input"
        else "$build_run/render-icon" "$icon_png"; fi
        iconset="$build_run/AppIcon.iconset"
        /bin/mkdir -p "$iconset"
        for size in 16 32 128 256 512; do
            doubled=$((size * 2))
            /usr/bin/sips -z "$size" "$size" "$icon_png" --out "$iconset/icon_${size}x${size}.png" >/dev/null
            /usr/bin/sips -z "$doubled" "$doubled" "$icon_png" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
        done
        /usr/bin/iconutil -c icns "$iconset" -o "$bundle_resources/AppIcon.icns"
        ;;
esac
/usr/bin/codesign --force --sign "$signing_identity" --timestamp=none --options runtime "$app_bundle"
/usr/bin/codesign --verify --deep --strict "$app_bundle"
"$bundle_macos/$app_executable" --self-test
helper_stage="$(/usr/bin/mktemp "$build_parent/.DocumentTool.XXXXXX")"
/usr/bin/ditto "$bundle_macos/DocumentTool" "$helper_stage"
/bin/mv -f "$helper_stage" "$build_parent/DocumentTool"
if [[ "${LOCAL_AGENT_BUILD_ONLY:-0}" == 1 ]]; then
    printf 'Build-Kopie: %s\n' "$app_bundle"
    exit 0
fi
install_stage="$(/usr/bin/mktemp -d "$install_parent/.local-agent-install.XXXXXX")"
staged_app="$install_stage/$app_name.app"
/usr/bin/ditto "$app_bundle" "$staged_app"
/usr/bin/codesign --verify --deep --strict "$staged_app"
check_destination
if [[ -d "$installed_app" ]]; then
    previous_app="$build_run/Previous.app"
    /bin/mv "$installed_app" "$previous_app"
fi
/usr/bin/python3 - "$staged_app" "$installed_app" <<'PY'
import os
import sys
source, destination = sys.argv[1:3]
if os.path.lexists(destination):
    raise SystemExit("Installationsziel wurde zwischenzeitlich belegt.")
os.rename(source, destination)
PY
printf '\nInstalliert: %s\nBuild-Kopie: %s\n' "$installed_app" "$app_bundle"
if [[ -n "$previous_app" ]]; then printf 'Vorherige Version: %s\n' "$previous_app"; fi
if [[ "${LOCAL_AGENT_NO_OPEN:-0}" != 1 ]]; then
    /usr/bin/open "$installed_app" || printf 'App im Finder öffnen.\n'
fi
