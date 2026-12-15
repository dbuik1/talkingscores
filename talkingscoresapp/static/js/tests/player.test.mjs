/* Reading a standard MIDI file: run with `node --test talkingscoresapp/static/js/tests`. */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "..", "player.js"), "utf8");
const scope = { window: {} };
new Function("window", source)(scope.window);
const { parseMidi, collect, assignChannels } = scope.window.TalkingScoresPlayer.reading;

const DIVISION = 96;

function variable(value) {
    const bytes = [value & 0x7f];
    let rest = value >> 7;
    while (rest) {
        bytes.unshift((rest & 0x7f) | 0x80);
        rest >>= 7;
    }
    return bytes;
}

function chunk(name, body) {
    const length = body.length;
    return [...name].map(c => c.charCodeAt(0)).concat(
        [(length >> 24) & 0xff, (length >> 16) & 0xff, (length >> 8) & 0xff, length & 0xff], body);
}

function header({ format = 1, tracks = 1, division = DIVISION } = {}) {
    return chunk("MThd", [(format >> 8) & 0xff, format & 0xff,
        (tracks >> 8) & 0xff, tracks & 0xff, (division >> 8) & 0xff, division & 0xff]);
}

function track(events) {
    return chunk("MTrk", events.concat(variable(0), [0xff, 0x2f, 0x00]));
}

function file(tracks, options) {
    return Uint8Array.from(header({ ...options, tracks: tracks.length })
        .concat(...tracks.map(track))).buffer;
}

const tempo = (microseconds) => variable(0).concat([0xff, 0x51, 0x03,
    (microseconds >> 16) & 0xff, (microseconds >> 8) & 0xff, microseconds & 0xff]);
// The second byte is the power of two the beat is written in: 1 is a minim, 3 a quaver.
// music21 repeats the closing speed on the final barline, so the file carries the
// end of the range even when it finishes in rests.
const tempoAfter = (delta, microseconds) => variable(delta).concat([0xff, 0x51, 0x03,
    (microseconds >> 16) & 0xff, (microseconds >> 8) & 0xff, microseconds & 0xff]);
const timeSignature = (beats, beatPower) => variable(0).concat([0xff, 0x58, 0x04, beats, beatPower, 24, 8]);
const noteOn = (delta, note, velocity = 90, channel = 0) => variable(delta).concat([0x90 | channel, note, velocity]);
const noteOff = (delta, note, channel = 0) => variable(delta).concat([0x80 | channel, note, 64]);
const programChange = (delta, channel, program) => variable(delta).concat([0xc0 | channel, program]);

test("a part that rests through the range keeps its place", () => {
    const conductor = tempo(500000);
    const resting = [];
    const sounding = noteOn(0, 60).concat(noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([conductor, resting, sounding])), 2);
    assert.equal(music.parts.length, 2);
    assert.equal(music.parts[0].length, 0);
    assert.equal(music.parts[1][0].note, 60);
});

test("a file with no conductor track lines up part for part", () => {
    const first = noteOn(0, 60).concat(noteOff(DIVISION, 60));
    const second = noteOn(0, 48).concat(noteOff(DIVISION, 48));
    const music = collect(parseMidi(file([first, second])), 2);
    assert.deepEqual(music.parts.map(notes => notes[0].note), [60, 48]);
});

test("two voices holding one pitch at once are both heard", () => {
    const events = noteOn(0, 60).concat(noteOn(DIVISION / 2, 60), noteOff(DIVISION / 2, 60), noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.parts[0].length, 2);
    assert.deepEqual(music.parts[0].map(n => Math.round(n.start * 1000)), [0, 250]);
    // The second voice strikes the pitch again, and it sounds until the later of the two ends.
    assert.deepEqual(music.parts[0].map(n => Math.round(n.end * 1000)), [246, 1000]);
});

test("a note off written as a note on with no force ends the note", () => {
    const events = noteOn(0, 62).concat(noteOn(DIVISION, 62, 0));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.parts[0].length, 1);
    assert.equal(Math.round(music.parts[0][0].end * 1000), 500);
});

test("running status carries the note on across events", () => {
    const events = variable(0).concat([0x90, 60, 90], variable(DIVISION), [62, 90],
        variable(0), [0x80, 60, 64], variable(0), [62, 64]);
    const music = collect(parseMidi(file([events])), 1);
    assert.deepEqual(music.parts[0].map(n => n.note), [60, 62]);
});

test("a metronome mark part way through changes what follows it", () => {
    const events = tempo(500000).concat(noteOn(0, 60), noteOff(DIVISION, 60),
        tempo(250000), noteOn(0, 62), noteOff(DIVISION, 62));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(Math.round(music.parts[0][1].start * 1000), 500);
    assert.equal(Math.round(music.parts[0][1].end * 1000), 750);
});

test("a compound meter is counted in dotted beats", () => {
    const events = timeSignature(6, 3).concat(tempo(500000),
        noteOn(0, 60), noteOff(DIVISION * 3, 60));   // one bar of 6/8
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.clicks.length, 2);
    assert.deepEqual(music.clicks.map(c => c.strong), [true, false]);
});

test("a change of time signature moves the strong beat", () => {
    const events = timeSignature(2, 1).concat(tempo(500000), noteOn(0, 60),
        noteOff(DIVISION * 4, 60), timeSignature(3, 1), noteOn(0, 62), noteOff(DIVISION * 6, 62));
    const music = collect(parseMidi(file([events])), 1);
    assert.deepEqual(music.clicks.map(c => c.strong), [true, false, true, false, false]);
});

test("percussion keeps its rhythm and its place among the parts", () => {
    const kit = noteOn(0, 38, 90, 9).concat(noteOff(DIVISION, 38, 9));
    const music = collect(parseMidi(file([kit])), 1);
    assert.equal(music.parts[0].length, 1);
    assert.equal(music.parts[0][0].percussion, true);
    assert.ok(music.duration > 0);
});

test("a note still sounding at the end of the track is held to the end", () => {
    // A note tied out of the last bar has no note off, so it runs to the closing
    // speed on the final barline rather than being dropped.
    const events = tempo(500000).concat(noteOn(0, 60), tempoAfter(DIVISION, 500000),
        variable(DIVISION), [0xff, 0x2f, 0x00]);
    const music = collect(parseMidi(Uint8Array.from(
        header({ tracks: 1 }).concat(chunk("MTrk", events))).buffer), 1);
    assert.equal(music.parts[0].length, 1);
    assert.equal(Math.round(music.parts[0][0].end * 1000), 500);
});

test("a range finishing in rests keeps its full length", () => {
    // Two bars of four four sounding one note: the writing stops at that note, the
    // closing speed marks the end of the range, and the end of track sits a beat
    // further on again, which is why it says nothing about how long the range is.
    const events = timeSignature(4, 2).concat(tempo(500000), noteOn(0, 60), noteOff(DIVISION, 60),
        tempoAfter(DIVISION * 7, 500000), variable(DIVISION), [0xff, 0x2f, 0x00]);
    const music = collect(parseMidi(Uint8Array.from(
        header({ tracks: 1 }).concat(chunk("MTrk", events))).buffer), 1);
    assert.equal(Math.round(music.duration * 1000), 4000);
    assert.equal(music.clicks.length, 8);
});

test("the end of track written past the range does not lengthen it", () => {
    const events = timeSignature(4, 2).concat(tempo(500000), noteOn(0, 60),
        noteOff(DIVISION * 4, 60), tempoAfter(0, 500000), variable(DIVISION), [0xff, 0x2f, 0x00]);
    const music = collect(parseMidi(Uint8Array.from(
        header({ tracks: 1 }).concat(chunk("MTrk", events))).buffer), 1);
    assert.equal(Math.round(music.duration * 1000), 2000);
    assert.equal(music.clicks.length, 4);
});

test("a file with more tracks than parts keeps them in the order written and says so", () => {
    const conductor = tempo(500000);
    const first = noteOn(0, 60).concat(noteOff(DIVISION, 60));
    const second = noteOn(0, 48).concat(noteOff(DIVISION, 48));
    const music = collect(parseMidi(file([conductor, first, second])), 1);
    assert.deepEqual(music.parts.map(notes => notes[0].note), [60, 48]);
    // The parts cannot be named from a file that does not line up with the score.
    assert.equal(music.matches, false);
});

test("a system message does not lose the rest of the track", () => {
    const events = noteOn(0, 60).concat(variable(0), [0xf2, 0x00, 0x01],
        variable(0), [0xf8], noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.parts[0].length, 1);
    assert.equal(Math.round(music.parts[0][0].end * 1000), 500);
});

test("a chunk longer than the file stops at the end of the file", () => {
    const bytes = new Uint8Array(file([noteOn(0, 60).concat(noteOff(DIVISION, 60))]));
    bytes[headerSize() + 5] = 0x7f;    // a length far past the last byte
    const music = collect(parseMidi(bytes.buffer), 1);
    assert.equal(music.parts[0].length, 1);
});

function headerSize() {
    return 14;
}

test("frame timing is refused rather than read at the wrong speed", () => {
    assert.throws(() => parseMidi(file([[]], { division: 0xe728 })), /frames/);
});

test("independent sequences are refused", () => {
    assert.throws(() => parseMidi(file([[]], { format: 2 })), /independent/);
});

test("a file that is not MIDI is refused", () => {
    assert.throws(() => parseMidi(Uint8Array.from([1, 2, 3]).buffer), /MIDI header/);
});

test("a delta time that never ends is refused", () => {
    const events = [0xff, 0xff, 0xff, 0xff, 0xff];
    assert.throws(() => parseMidi(Uint8Array.from(header({ tracks: 1 }).concat(chunk("MTrk", events))).buffer),
        /too long|no status/);
});

test("a program change before the notes names the channel and instrument", () => {
    const events = programChange(0, 2, 40).concat(noteOn(0, 60, 90, 2), noteOff(DIVISION, 60, 2));
    const music = collect(parseMidi(file([events])), 1);
    assert.deepEqual(music.channels[0], { number: 2, program: 40 });
});

test("a part missing from the file is padded with no channel", () => {
    const events = noteOn(0, 60).concat(noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([events])), 2);
    assert.deepEqual(music.channels[1], { number: -1, program: 0 });
});

/* Playing the whole score alongside a group. */

function control() {
    const handlers = {};
    return {
        addEventListener(type, fn) { handlers[type] = fn; },
        fire(type) { handlers[type](); }
    };
}

function stubAudioContext() {
    return class {
        constructor() {
            this.currentTime = 0;
            this.state = "running";
            this.destination = {};
        }
        resume() { return Promise.resolve(); }
        createGain() {
            return {
                gain: {
                    value: 1,
                    setValueAtTime() {},
                    setTargetAtTime() {},
                    linearRampToValueAtTime() {},
                    exponentialRampToValueAtTime() {},
                    cancelScheduledValues() {}
                },
                connect() {},
                disconnect() {}
            };
        }
        createDynamicsCompressor() {
            const setting = () => ({ value: 0 });
            return {
                threshold: setting(), knee: setting(), ratio: setting(), attack: setting(), release: setting(),
                connect() {},
                disconnect() {}
            };
        }
        createOscillator() {
            return {
                type: "",
                frequency: { value: 0, setValueAtTime() {} },
                connect() {},
                start() {},
                stop() {}
            };
        }
    };
}

// player.js reads the bare name "fetch" rather than "window.fetch", which in a
// browser is the same binding either way because window is the global object.
// This harness gives it a separate plain object as "window", so the stub has to
// replace the real global fetch to be seen by the code under test.
function stubWindow(buffer, requested) {
    scope.window.AudioContext = stubAudioContext();
    scope.window.setInterval = () => 1;
    scope.window.clearInterval = () => {};
    scope.window.setTimeout = setTimeout;
    scope.window.clearTimeout = clearTimeout;
    globalThis.fetch = (url) => {
        requested.push(url);
        return Promise.resolve({ ok: true, arrayBuffer: () => Promise.resolve(buffer) });
    };
}

function playerControls() {
    const announcements = [];
    return {
        status: { textContent: "" },
        announce: (text) => announcements.push(text),
        announcements,
        play: control(),
        playAll: control(),
        stop: control(),
        speed: { value: "100", addEventListener() {} },
        click: { checked: false, addEventListener() {} },
        repeat: { checked: false },
        rangeLabel: (start, end) => "bars " + start + " to " + end,
        remember() {}
    };
}

const wholeScoreData = {
    firstBar: 1,
    lastBar: 8,
    midi: {
        base: "/midis/x/y.musicxml",
        parts: [{ index: 0, label: "Part", read: true }],
        voices: [{ parts: [0], label: "Part" }]
    }
};

const wholeScoreBuffer = file([tempo(500000).concat(noteOn(0, 60), noteOff(DIVISION, 60))]);

async function settle() {
    await new Promise((resolve) => setImmediate(resolve));
    await new Promise((resolve) => setImmediate(resolve));
}

test("the whole-score control loads and plays every bar of the score, with its repeats", async () => {
    const requested = [];
    stubWindow(wholeScoreBuffer, requested);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.fire("click");
    assert.deepEqual(requested, ["/midis/x/y.musicxml?start=1&end=8&repeats=1"]);
    assert.equal(controls.status.textContent, "Loading the whole score.");
    await settle();
    assert.equal(controls.status.textContent, "Playing the whole score.");
    // A file that arrives at once is announced only as playing.
    assert.deepEqual(controls.announcements, ["Playing the whole score."]);
});

test("moving to another group while the whole score plays leaves it playing", async () => {
    const requested = [];
    stubWindow(wholeScoreBuffer, requested);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.fire("click");
    await settle();
    player.groupChanged({ start: 3, end: 4 });
    assert.equal(controls.status.textContent, "Playing the whole score.");
});

test("playing a group while the whole score plays switches to that group and back", async () => {
    const requested = [];
    stubWindow(wholeScoreBuffer, requested);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.fire("click");
    await settle();
    player.groupChanged({ start: 3, end: 4 });
    controls.play.fire("click");
    await settle();
    assert.equal(requested[requested.length - 1], "/midis/x/y.musicxml?start=3&end=4");
    assert.equal(controls.status.textContent, "Playing bars 3 to 4.");
    player.groupChanged({ start: 5, end: 6 });
    assert.equal(controls.status.textContent, "Playback stopped. Bars 5 to 6 ready to play.");
});

test("stopping while the whole score plays names the open group, not the whole score", async () => {
    const requested = [];
    stubWindow(wholeScoreBuffer, requested);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.fire("click");
    await settle();
    controls.stop.fire("click");
    assert.equal(controls.status.textContent, "Playback stopped. Bars 1 to 2 ready to play.");
});

// Each request waits until the test answers it, so a late answer can be tried.
function stubWindowByHand(buffer) {
    stubWindow(buffer, []);
    const waiting = [];
    globalThis.fetch = (url) => new Promise((resolve, reject) => {
        waiting.push({
            url,
            answer: () => resolve({ ok: true, arrayBuffer: () => Promise.resolve(buffer) }),
            fail: () => reject(new TypeError("network"))
        });
    });
    return waiting;
}

test("a load answered after another range was chosen does not start the first", async () => {
    const waiting = stubWindowByHand(wholeScoreBuffer);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.play.fire("click");
    controls.playAll.fire("click");
    waiting[1].answer();
    await settle();
    assert.equal(controls.status.textContent, "Playing the whole score.");
    waiting[0].answer();
    await settle();
    assert.equal(controls.status.textContent, "Playing the whole score.");
    assert.deepEqual(controls.announcements, ["Playing the whole score."]);
});

test("a load that fails after the reader stopped says nothing", async () => {
    const waiting = stubWindowByHand(wholeScoreBuffer);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.play.fire("click");
    controls.play.fire("click");
    assert.equal(controls.status.textContent, "Playback stopped. Bars 1 to 2 ready to play.");
    waiting[0].fail();
    await settle();
    assert.equal(controls.status.textContent, "Playback stopped. Bars 1 to 2 ready to play.");
});

test("a lost load names the button to press again", async () => {
    const waiting = stubWindowByHand(wholeScoreBuffer);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.fire("click");
    waiting[0].fail();
    await settle();
    assert.equal(controls.status.textContent,
        "The audio for the whole score did not arrive. Check your connection and press Play the whole score again.");
});

test("a slow load is announced once while the reader waits", async () => {
    const waiting = stubWindowByHand(wholeScoreBuffer);
    const controls = playerControls();
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.play.fire("click");
    assert.equal(controls.status.textContent, "Loading bars 1 to 2.");
    await new Promise((resolve) => setTimeout(resolve, 800));
    assert.deepEqual(controls.announcements, ["Loading bars 1 to 2."]);
    waiting[0].answer();
    await settle();
    assert.deepEqual(controls.announcements, ["Loading bars 1 to 2.", "Playing bars 1 to 2."]);
});

test("a bar's start in crotchets lands on the file's own clock", () => {
    // Four crotchets at 120 a minute, then the speed halves.
    const events = tempo(500000).concat(noteOn(0, 60), noteOff(DIVISION * 4, 60),
        tempoAfter(0, 1000000), noteOn(0, 62), noteOff(DIVISION * 4, 62));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.at(0), 0);
    assert.equal(music.at(4), 2);
    assert.equal(music.at(6), 4);
});

const marker = (delta, text) => variable(delta).concat([0xff, 0x06, text.length], [...text].map(c => c.charCodeAt(0)));

test("a note written as stopping before it starts ends where it starts", () => {
    // A grace note can be written this way: the stop, then the start, at one instant.
    const events = noteOff(0, 74).concat(noteOn(0, 74), noteOn(0, 72), noteOff(DIVISION * 4, 72));
    const music = collect(parseMidi(file([events])), 1);
    const grace = music.parts[0].find(n => n.note === 74);
    assert.equal(grace.end, grace.start);
    assert.equal(Math.round(music.parts[0].find(n => n.note === 72).end * 1000), 2000);
});

test("two voices starting one pitch together sound it once", () => {
    const events = noteOn(0, 60).concat(noteOn(0, 60, 70), noteOff(DIVISION, 60), noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([events])), 1);
    assert.equal(music.parts[0].length, 1);
    assert.equal(music.parts[0][0].velocity, 90);
});

test("a note struck again as the last one stops is let go first", () => {
    const events = noteOn(0, 60).concat(noteOff(DIVISION, 60), noteOn(0, 60), noteOff(DIVISION, 60));
    const music = collect(parseMidi(file([events])), 1);
    assert.ok(music.parts[0][0].end < music.parts[0][1].start);
});

test("the bar markers name each bar as it is reached and belong to no part", () => {
    const conductor = tempo(500000);
    const notes = noteOn(0, 60).concat(noteOff(DIVISION * 4, 60), noteOn(0, 62), noteOff(DIVISION * 4, 62),
        noteOn(0, 60), noteOff(DIVISION * 4, 60));
    const markers = marker(0, "bar 1").concat(marker(DIVISION * 4, "bar 2"), marker(DIVISION * 4, "bar 1"));
    const music = collect(parseMidi(file([conductor, notes, markers])), 1);
    assert.equal(music.matches, true);
    assert.equal(music.parts.length, 1);
    assert.deepEqual(music.bars.map(b => [b.number, b.at]), [[1, 0], [2, 2], [1, 4]]);
});

test("every part gets a channel of its own, and percussion stays on its channel", () => {
    // Two violins written on one channel, a piano's two staves on another, and a drum kit.
    const written = [{ number: 2, program: 40 }, { number: 2, program: 40 }, { number: 0, program: 0 },
        { number: 0, program: 0 }, { number: 9, program: 0 }, { number: -1, program: 0 }];
    assert.deepEqual(assignChannels(written), [0, 1, 2, 3, 9, -1]);
});

test("past fifteen parts a channel is shared with the same instrument", () => {
    const written = [];
    for (let index = 0; index < 15; index++) {
        written.push({ number: 0, program: index });
    }
    written.push({ number: 0, program: 3 });
    const given = assignChannels(written);
    assert.equal(new Set(given.slice(0, 15)).size, 15);
    assert.ok(!given.includes(9));
    assert.equal(given[15], given[3]);
});

test("a run written for the sequencer reads back with its notes and instruments", () => {
    const { writeMidi, presetsFor } = scope.window.TalkingScoresPlayer.reading;
    const music = {
        parts: [[{ start: 0, end: 0.5, note: 67, velocity: 80 }, { start: 0.5, end: 1, note: 67, velocity: 80 }],
            [{ start: 0.25, end: 1.5, note: 38, velocity: 100, percussion: true }]],
        channels: [{ number: 0, program: 40 }, { number: 9, program: 0 }],
        clicks: [{ start: 0, strong: true }, { start: 1, strong: false }],
        duration: 2
    };
    const channels = assignChannels(music.channels, [15]);
    assert.deepEqual(channels, [0, 9]);
    const read = parseMidi(writeMidi(music, channels));
    const notes = read.tracks[0].filter(e => e.kind === "on");
    assert.deepEqual(notes.map(e => [e.channel, e.note]), [[0, 67], [15, 76], [9, 38], [0, 67], [15, 77]]);
    assert.deepEqual(read.tracks[0].filter(e => e.kind === "program").map(e => [e.channel, e.program]), [[15, 0], [0, 40]]);
    // The same pitch struck again stops before it starts, so the second note is not cut short.
    const atHalf = read.tracks[0].filter(e => e.ticks === 960 && e.channel === 0).map(e => e.kind);
    assert.deepEqual(atHalf, ["off", "on"]);
    assert.deepEqual(presetsFor(music, channels, false).sort(), ["0:40", "128:0"]);
    assert.deepEqual(presetsFor({ channels: [{ number: 0, program: 73 }] }, [0], false), ["0:73"]);
    assert.deepEqual(presetsFor({ channels: [{ number: 0, program: 73 }] }, [0], true).sort(), ["0:73", "128:0"]);
});

test("a whole score of 20,000 notes is written for the sequencer in well under a second", () => {
    const { writeMidi } = scope.window.TalkingScoresPlayer.reading;
    const parts = [[], []];
    for (let index = 0; index < 20000; index++) {
        parts[index % 2].push({ start: index * 0.05, end: index * 0.05 + 0.04, note: 60 + index % 12, velocity: 80 });
    }
    const music = { parts, channels: [{ number: 0, program: 0 }, { number: 1, program: 40 }], clicks: [], duration: 1001 };
    const began = performance.now();
    const written = writeMidi(music, [0, 1]);
    assert.ok(performance.now() - began < 1000);
    const read = parseMidi(written);
    assert.equal(read.tracks[0].filter(e => e.kind === "on").length, 20000);
});

test("a channel kept for the metronome click is given to no part", () => {
    const written = [];
    for (let index = 0; index < 16; index++) {
        written.push({ number: 0, program: index });
    }
    const given = assignChannels(written, [15]);
    assert.ok(!given.includes(15));
    assert.ok(!given.includes(9));
    assert.equal(new Set(given).size, 14);
});

test("one playback state drives the key label, the status line and the playing mark", async () => {
    stubWindow(wholeScoreBuffer, []);
    const controls = playerControls();
    const marks = [];
    controls.playback = (what) => marks.push(what);
    const player = scope.window.TalkingScoresPlayer(wholeScoreData, controls);
    player.groupChanged({ start: 1, end: 2 });
    controls.play.fire("click");
    await settle();
    assert.equal(controls.status.textContent, "Playing bars 1 to 2.");
    assert.equal(marks[marks.length - 1], "group");
    controls.play.fire("click");
    assert.equal(controls.status.textContent, "Playback stopped. Bars 1 to 2 ready to play.");
    assert.equal(marks[marks.length - 1], "");
    controls.playAll.fire("click");
    await settle();
    assert.equal(marks[marks.length - 1], "whole");
});
