#!/bin/zsh
set -eu
project=${0:A:h:h}
bundle="${1:-$project/output/真机巡测.app}"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
icon_work=$(mktemp -d)
trap 'rm -r "$icon_work"' EXIT
mkdir "$icon_work/AppIcon.iconset"
xcrun swift "$project/desktop/icon.swift" "$icon_work/AppIcon.iconset"
iconutil -c icns "$icon_work/AppIcon.iconset" -o "$bundle/Contents/Resources/AppIcon.icns"
python3 - "$project" "$bundle/Contents/Info.plist" <<'PY'
import plistlib, sys
with open(sys.argv[2], 'wb') as file:
    plistlib.dump({
        'CFBundleIdentifier': 'local.devicecheck.desktop',
        'CFBundleName': '真机巡测',
        'CFBundleDisplayName': '真机巡测',
        'CFBundleIconFile': 'AppIcon',
        'CFBundleExecutable': 'DeviceCheck',
        'CFBundlePackageType': 'APPL',
        'CFBundleVersion': '2',
        'CFBundleShortVersionString': '1.0',
        'LSMinimumSystemVersion': '13.0',
        'NSAppTransportSecurity': {'NSAllowsLocalNetworking': True},
        'DeviceCheckProject': sys.argv[1],
    }, file)
PY
xcrun swiftc -O -target "$(uname -m)-apple-macos13.0" "$project/desktop/main.swift" -o "$bundle/Contents/MacOS/DeviceCheck"
codesign --force --sign - "$bundle"
