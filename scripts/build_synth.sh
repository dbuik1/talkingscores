#!/bin/sh
# Rebuilds the vendored synthesizer from the spessasynth_lib package on npm.
# The page loads classic scripts, so the library is bundled into one file that
# exposes itself as window.SpessaSynth; its audio worklet processor is already
# self-contained and is copied as it is.
#
# Every version is pinned, the transitive ones through overrides: spessasynth_lib
# asks for spessasynth_core at "latest", so an unpinned run bundles whatever
# core is newest and can fail to build or change the player's API. With these
# pins the output matches the committed bundle byte for byte. To upgrade, change
# the versions together, rebuild, and check playback on a score page.
set -eu
SPESSASYNTH_LIB=4.3.14
SPESSASYNTH_CORE=4.3.22
STB_VORBIS=0.0.6
ESBUILD=0.28.2
BANNER="/* spessasynth_lib $SPESSASYNTH_LIB, spessasynth_core $SPESSASYNTH_CORE, stb-vorbis $STB_VORBIS; bundled by scripts/build_synth.sh with esbuild $ESBUILD */"

cd "$(dirname "$0")/.."
VENDOR=talkingscoresapp/static/js/vendor
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cat > "$WORK/package.json" <<JSON
{
  "name": "talkingscores-synth-build",
  "version": "1.0.0",
  "private": true,
  "dependencies": {
    "spessasynth_lib": "$SPESSASYNTH_LIB",
    "spessasynth_core": "$SPESSASYNTH_CORE",
    "stb-vorbis": "$STB_VORBIS",
    "esbuild": "$ESBUILD"
  },
  "overrides": {
    "spessasynth_core": "$SPESSASYNTH_CORE",
    "stb-vorbis": "$STB_VORBIS"
  }
}
JSON
(cd "$WORK" && npm install --no-audit --no-fund >/dev/null)
"$WORK/node_modules/.bin/esbuild" "$WORK/node_modules/spessasynth_lib/dist/index.js" \
    --bundle --format=iife --global-name=SpessaSynth --minify \
    --banner:js="$BANNER" --outfile="$VENDOR/spessasynth.js"
cp "$WORK/node_modules/spessasynth_lib/dist/spessasynth_processor.min.js" "$VENDOR/"
cp "$WORK/node_modules/spessasynth_lib/LICENSE" "$VENDOR/spessasynth-LICENSE.txt"
echo "$BANNER"
