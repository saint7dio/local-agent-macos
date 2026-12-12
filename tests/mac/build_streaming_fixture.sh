#!/bin/bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
bundle="$root/desktop/build/StreamingFixture.app"
mkdir -p "$bundle/Contents/MacOS"
sources=()
for source in "$root"/desktop/Sources/*.swift; do
    if [[ "$source" != "$root/desktop/Sources/LocalAgentApp.swift" ]]; then sources+=("$source"); fi
done
/usr/bin/xcrun swiftc -swift-version 6 -O -whole-module-optimization -parse-as-library -D STREAMING_BENCHMARK \
    -target arm64-apple-macosx14.0 -module-cache-path "$root/desktop/build/benchmark-cache" \
    -framework SwiftUI -framework AppKit -framework WebKit -framework UserNotifications \
    "${sources[@]}" "$root/tests/mac/BenchmarkRenderers.swift" "$root/tests/mac/StreamingBenchmark.swift" \
    -o "$bundle/Contents/MacOS/StreamingFixture"
/usr/bin/python3 - "$bundle/Contents/Info.plist" <<'PY'
import plistlib,sys
with open(sys.argv[1],'wb') as stream:
    plistlib.dump(dict(CFBundleIdentifier='local.agent.streaming-fixture',CFBundleExecutable='StreamingFixture',
        CFBundleName='Synthetic Streaming Fixture',CFBundlePackageType='APPL',CFBundleVersion='1',
        LSMinimumSystemVersion='14.0',NSPrincipalClass='NSApplication',NSHighResolutionCapable=True),stream)
PY
/usr/bin/codesign --force --sign - "$bundle"
printf 'Synthetic fixture: %s\n' "$bundle"
