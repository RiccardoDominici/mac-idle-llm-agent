#!/bin/bash
# Builds IdleAgent.app (menu bar only) with the command-line toolchain alone (no Xcode).
set -euo pipefail
cd "$(dirname "$0")"

# .noindex: Spotlight ignores the folder, so the only IdleAgent.app it finds is the installed one
APP="build.noindex/IdleAgent.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
# the icon is drawn by icon/make_icon.swift (rerun it and iconutil only to change the design)
cp icon/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"

# translations: every text in every language, with the same placeholders, or no build
python3 l10n_check.py
LANGS=""
for lproj in Resources/*.lproj; do
    cp -R "$lproj" "$APP/Contents/Resources/"
    LANGS="$LANGS<string>$(basename "$lproj" .lproj)</string>"
done

swiftc -O -swift-version 5 -target "$(uname -m)-apple-macosx13.0" \
    -framework AppKit \
    -o "$APP/Contents/MacOS/IdleAgent" \
    Sources/*.swift

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>Idle Agent</string>
    <key>CFBundleDisplayName</key><string>Idle Agent</string>
    <key>CFBundleIdentifier</key><string>io.github.mac-idle-llm-agent.menubar</string>
    <key>CFBundleExecutable</key><string>IdleAgent</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.1.0</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
    <key>CFBundleDevelopmentRegion</key><string>en</string>
    <key>CFBundleLocalizations</key><array>$LANGS</array>
    <key>CFBundleAllowMixedLocalizations</key><false/>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSUIElement</key><true/>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

plutil -lint "$APP/Contents/Info.plist" >/dev/null
codesign --force --sign - "$APP" 2>/dev/null
echo "Built: $(pwd)/$APP"
