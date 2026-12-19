#!/bin/bash
# Builds dist/My-Librarian-<version>-arm64.dmg: an app that contains Python and everything else it needs.
#
# Without a certificate the app is signed ad hoc, and macOS makes users approve it in System Settings. To avoid that:
#   SIGN_IDENTITY="Developer ID Application: …"  signs it
#   NOTARY_PROFILE=name                          also notarises it (see `xcrun notarytool store-credentials`)
set -euo pipefail
cd "$(dirname "$0")/.."
[ "$(uname -m)" = arm64 ] || { echo "Build on a Mac with Apple silicon."; exit 1; }

IDENTITY="${SIGN_IDENTITY:--}"
VERSION="$(uv version --short)"
BUILD="$PWD/build"
APP="$BUILD/dmg/My Librarian.app"
DMG="$PWD/dist/My-Librarian-$VERSION-arm64.dmg"
PY="$APP/Contents/Resources/python"
rm -rf "$BUILD"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" dist

echo "Python and packages"
# a fresh copy: the one installed on this computer may hold other packages
UV_PYTHON_INSTALL_DIR="$BUILD/uv-python" uv python install --quiet --no-bin 3.13
cp -R "$(echo "$BUILD"/uv-python/cpython-3.13.*)" "$PY"
rm -f "$PY"/lib/python3.*/EXTERNALLY-MANAGED
uv export --quiet --locked --extra app --no-dev --no-emit-project -o "$BUILD/requirements.txt"
uv pip install --quiet --python "$PY/bin/python3" --link-mode copy -r "$BUILD/requirements.txt"
uv build --quiet --wheel -o "$BUILD/wheel"
uv pip install --quiet --python "$PY/bin/python3" --link-mode copy --no-deps "$BUILD"/wheel/*.whl
# not needed at run time; scripts in bin/ carry paths of this computer
rm -rf "$PY"/include "$PY"/share "$PY"/lib/{tcl*,tk*,itcl*,thread*,libtcl*,libtk*,pkgconfig} \
       "$PY"/lib/python3.13/{test,idlelib,tkinter,turtledemo,ensurepip,config-3.13-darwin} "$PY"/lib/python3.13/site-packages/pip*
find "$PY/bin" -mindepth 1 ! -name 'python3' ! -name 'python3.13' -delete
find "$PY" -name '__pycache__' -type d -prune -exec rm -rf {} +
find "$PY" \( -name direct_url.json -o -name uv_cache.json -o -name '_tkinter*' \) -delete
# uv records where Python was installed on this computer; nothing at run time needs it
install_name_tool -id @rpath/libpython3.13.dylib "$PY/lib/libpython3.13.dylib" 2>/dev/null
grep -rlI "$HOME" "$PY" | while read -r f; do LC_ALL=C sed -i '' "s#$HOME[^'\" ]*/cpython-3.13[^/'\" ]*#/python#g" "$f"; done
# compiled ahead, without time stamps: nothing is written into the signed app later
"$PY/bin/python3" -m compileall -q --invalidation-mode unchecked-hash -s "$PY" -p python "$PY/lib" || true

echo "App"
clang -O2 -Wall -arch arm64 -mmacosx-version-min=14.0 -o "$APP/Contents/MacOS/My Librarian" macos/launcher.c
cp "$APP/Contents/MacOS/My Librarian" "$APP/Contents/MacOS/lit"
cp src/my_librarian/ui/icon.icns "$APP/Contents/Resources/AppIcon.icns"
cp LICENSE "$APP/Contents/Resources/LICENSE.txt"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>My Librarian</string>
  <key>CFBundleDisplayName</key><string>My Librarian</string>
  <key>CFBundleIdentifier</key><string>io.github.my-librarian.app</string>
  <key>CFBundleExecutable</key><string>My Librarian</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>© 2026 Shengqiao Lin. AGPL-3.0-or-later. Source: github.com/poliscinotdatasci/my-librarian</string>
</dict></plist>
PLIST

if grep -rqaF "$HOME" "$APP"; then
  echo "The app still contains paths of this computer:"; grep -rlaF "$HOME" "$APP"; exit 1
fi

echo "Signing ($IDENTITY)"
SIGN=(codesign --force --sign "$IDENTITY")
[ "$IDENTITY" = - ] || SIGN+=(--timestamp --options runtime --entitlements macos/entitlements.plist)
find "$APP/Contents/Resources" -type f \( -name '*.so' -o -name '*.dylib' -o -name 'python3.13' \) -print0 | xargs -0 "${SIGN[@]}" 2>/dev/null
"${SIGN[@]}" "$APP/Contents/MacOS/lit"
"${SIGN[@]}" "$APP"
codesign --verify --deep --strict "$APP"

echo "Disk image"
ln -s /Applications "$BUILD/dmg/Applications"
rm -f "$DMG"
hdiutil create -quiet -volname "My Librarian" -srcfolder "$BUILD/dmg" -fs HFS+ -format ULMO "$DMG"
if [ "$IDENTITY" != - ]; then
  codesign --force --sign "$IDENTITY" --timestamp "$DMG"
  if [ -n "${NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$DMG" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DMG"
  fi
fi
rm -rf "$BUILD"
ls -lh "$DMG"
shasum -a 256 "$DMG"
