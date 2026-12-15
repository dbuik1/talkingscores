#!/bin/sh
# Splits talkingscoresapp/static/sound/GeneralUserGS.sf3 into one sound bank per
# preset in talkingscoresapp/static/sound/presets/, named {bank}-{program}.sf3,
# with index.json mapping "bank:program" to file, size and preset name. A score
# page can then fetch only the presets its parts use. GM/GS drum kits are under
# bank 128. Samples keep their Ogg Vorbis data unchanged; a sample shared by
# several presets is stored once in each of their files, so the folder as a
# whole is larger than the original bank.
#
# Every version is pinned, the transitive ones through overrides, and matches
# scripts/build_synth.sh, so the files are written by the same spessasynth_core
# that plays them. Earlier .sf3 files and index.json in the folder are replaced.
set -eu
SPESSASYNTH_CORE=4.3.22
STB_VORBIS=0.0.6

cd "$(dirname "$0")/.."
SOURCE=talkingscoresapp/static/sound/GeneralUserGS.sf3
OUT=talkingscoresapp/static/sound/presets
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
cat > "$WORK/package.json" <<JSON
{
  "name": "talkingscores-sound-bank-split",
  "version": "1.0.0",
  "private": true,
  "dependencies": {
    "spessasynth_core": "$SPESSASYNTH_CORE",
    "stb-vorbis": "$STB_VORBIS"
  },
  "overrides": {
    "stb-vorbis": "$STB_VORBIS"
  }
}
JSON
(cd "$WORK" && npm install --no-audit --no-fund >/dev/null)
node scripts/split_sound_bank.mjs "$WORK/node_modules/spessasynth_core/dist/index.js" "$SOURCE" "$OUT"
