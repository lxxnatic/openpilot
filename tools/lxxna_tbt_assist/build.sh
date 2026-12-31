#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SDK_ROOT="${ANDROID_HOME:-/opt/android-sdk}"
BUILD_TOOLS="$SDK_ROOT/build-tools/35.0.0"
ANDROID_JAR="$SDK_ROOT/platforms/android-35/android.jar"

BUILD_DIR="$APP_DIR/build"
DIST_DIR="$APP_DIR/dist"
KEYSTORE="$BUILD_DIR/lxxna_release.jks"
OUT_APK="$DIST_DIR/LXXNA_TBT_Assist-v1.0.2.apk"

rm -rf "$BUILD_DIR/compiled" "$BUILD_DIR/gen" "$BUILD_DIR/classes" "$BUILD_DIR/dex" \
       "$BUILD_DIR/unsigned.apk" "$BUILD_DIR/aligned.apk"
mkdir -p "$BUILD_DIR/compiled" "$BUILD_DIR/gen" "$BUILD_DIR/classes" "$BUILD_DIR/dex" "$DIST_DIR"

echo "[1/6] Compiling resources with aapt2..."
"$BUILD_TOOLS/aapt2" compile --dir "$APP_DIR/res" -o "$BUILD_DIR/compiled/resources.zip"

echo "[2/6] Linking APK and generating R.java..."
"$BUILD_TOOLS/aapt2" link \
  -o "$BUILD_DIR/unsigned.apk" \
  -I "$ANDROID_JAR" \
  --manifest "$APP_DIR/AndroidManifest.xml" \
  --java "$BUILD_DIR/gen" \
  --auto-add-overlay \
  "$BUILD_DIR/compiled/resources.zip"

echo "[3/6] Compiling Java sources (release 11)..."
mapfile -t JAVA_FILES < <(find "$APP_DIR/src" "$BUILD_DIR/gen" -name "*.java" | sort)
javac --release 11 -encoding UTF-8 -cp "$ANDROID_JAR" -d "$BUILD_DIR/classes" "${JAVA_FILES[@]}"

echo "[4/6] Dexing bytecode with d8..."
mapfile -t CLASS_FILES < <(find "$BUILD_DIR/classes" -name "*.class" | sort)
"$BUILD_TOOLS/d8" --lib "$ANDROID_JAR" --min-api 26 --output "$BUILD_DIR/dex" "${CLASS_FILES[@]}"

echo "[5/6] Packaging classes.dex & zipaligning..."
cp "$BUILD_DIR/unsigned.apk" "$BUILD_DIR/dexed.apk"
(cd "$BUILD_DIR/dex" && zip -q -u "$BUILD_DIR/dexed.apk" classes.dex)
"$BUILD_TOOLS/zipalign" -f -p 4 "$BUILD_DIR/dexed.apk" "$BUILD_DIR/aligned.apk"

if [ ! -f "$KEYSTORE" ]; then
  echo "[6/6] Generating local signing keystore..."
  keytool -genkeypair -v \
    -keystore "$KEYSTORE" \
    -storepass lxxnatic2026 \
    -keypass lxxnatic2026 \
    -alias lxxna \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=LXXNATIC, OU=Openpilot, O=LXXNATIC, C=KR" >/dev/null 2>&1
else
  echo "[6/6] Signing APK with existing local keystore..."
fi

"$BUILD_TOOLS/apksigner" sign \
  --ks "$KEYSTORE" \
  --ks-pass pass:lxxnatic2026 \
  --key-pass pass:lxxnatic2026 \
  --ks-key-alias lxxna \
  --out "$OUT_APK" \
  "$BUILD_DIR/aligned.apk"

"$BUILD_TOOLS/apksigner" verify "$OUT_APK"
ls -lh "$OUT_APK"
echo "Done: $OUT_APK"
