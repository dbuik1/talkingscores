// Splits one SF2/SF3 sound bank into one small bank per preset, so a page can
// fetch only the instruments a score uses.
//
// Usage: node split_sound_bank.mjs <spessasynth_core index.js> <input.sf3> <output dir>
//
// Each output holds one preset with its instruments and samples, at the bank
// and program numbers it has in the input. Samples keep their Ogg Vorbis data
// byte for byte, so nothing is re-encoded and the outputs together stay close
// to the size of the input. GM/GS drum kits are named under bank 128, the
// number they carry in an SF2 file. index.json maps "bank:program" to the file.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [corePath, inputPath, outDir] = process.argv.slice(2);
if (!corePath || !inputPath || !outDir) {
    console.error("Usage: node split_sound_bank.mjs <spessasynth_core index.js> <input.sf3> <output dir>");
    process.exit(2);
}

const { SoundBankLoader, BasicSoundBank } = await import(pathToFileURL(path.resolve(corePath)).href);

function toArrayBuffer(buf) {
    return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
}

function bankOf(preset) {
    return preset.isGMGSDrum ? 128 : preset.bankMSB;
}

function usedSamples(preset) {
    const samples = new Set();
    for (const pz of preset.zones) {
        for (const iz of pz.instrument.zones) {
            samples.add(iz.sample);
            if (iz.sample.linkedSample) samples.add(iz.sample.linkedSample);
        }
    }
    return samples;
}

await BasicSoundBank.isSF3DecoderReady;
const source = SoundBankLoader.fromArrayBuffer(toArrayBuffer(fs.readFileSync(inputPath)));

// clonePreset, cloneInstrument and cloneSample reuse an element that has the
// same name, so duplicate names inside the input would merge distinct samples.
for (const list of [source.instruments, source.samples]) {
    const names = new Set();
    for (const item of list) {
        if (names.has(item.name)) throw new Error(`Duplicate name in the input: ${item.name}`);
        names.add(item.name);
    }
}

fs.mkdirSync(outDir, { recursive: true });
for (const old of fs.readdirSync(outDir)) {
    if (old.endsWith(".sf3") || old === "index.json") fs.rmSync(path.join(outDir, old));
}

const index = { version: 1, presets: {} };
let total = 0;
for (const preset of source.presets) {
    if (preset.bankLSB !== 0) throw new Error(`Bank LSB ${preset.bankLSB} has no place in the file name: ${preset.name}`);
    const bank = bankOf(preset);
    // The score page asks only for the 128 General MIDI sounds and the standard
    // drum kit. Each file carries its own copy of every sample it shares, so
    // the variation banks and other kits would add 30 MB nothing plays.
    if (!(bank === 0 || (bank === 128 && preset.program === 0))) continue;
    const key = `${bank}:${preset.program}`;
    if (index.presets[key]) throw new Error(`Two presets at ${key}`);

    const single = new BasicSoundBank();
    single.soundBankInfo = { ...source.soundBankInfo, version: { ...source.soundBankInfo.version } };
    single.defaultModulators = source.defaultModulators;
    single.customDefaultModulators = source.customDefaultModulators;
    single.clonePreset(preset);
    single.flush();

    const expected = usedSamples(preset);
    if (single.samples.length !== expected.size) {
        throw new Error(`${key} ${preset.name}: ${single.samples.length} samples written, ${expected.size} used`);
    }
    if (single.samples.some((s) => !s.isCompressed)) throw new Error(`${key} ${preset.name}: a sample lost its Ogg data`);

    const file = `${bank}-${preset.program}.sf3`;
    const bytes = new Uint8Array(single.writeSF2({ software: "Talking Scores split_sound_bank.mjs" }));

    // Loads the file back: one preset, at the same numbers, every sample still Ogg.
    const check = SoundBankLoader.fromArrayBuffer(bytes.buffer);
    const [only] = check.presets;
    if (check.presets.length !== 1 || bankOf(only) !== bank || only.program !== preset.program || only.name !== preset.name) {
        throw new Error(`${file} does not load back as ${key} ${preset.name}`);
    }
    if (check.samples.length !== expected.size || check.samples.some((s) => !s.isCompressed)) {
        throw new Error(`${file} lost samples or their Ogg data when loaded back`);
    }

    fs.writeFileSync(path.join(outDir, file), bytes);
    index.presets[key] = { file, bytes: bytes.length, name: preset.name };
    total += bytes.length;
}

fs.writeFileSync(path.join(outDir, "index.json"), JSON.stringify(index, null, 1) + "\n");
console.log(`${Object.keys(index.presets).length} presets, ${total} bytes, from ${fs.statSync(inputPath).size} bytes`);
