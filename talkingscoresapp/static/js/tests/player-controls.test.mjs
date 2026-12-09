/* The play buttons, what they announce and what they ask the server for, against a
   stand-in for the browser's audio: run with `node --test talkingscoresapp/static/js/tests`. */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "..", "player.js"), "utf8");

// Any audio node: every property is another node, and every call returns one.
function node() {
    return new Proxy(function () {}, {
        get: (target, name) => (name in target ? target[name] : (target[name] = node())),
        apply: () => node()
    });
}

class FakeContext {
    constructor() { this.currentTime = 0; this.state = "running"; this.destination = node(); }
    resume() { return Promise.resolve(); }
    createDynamicsCompressor() { return node(); }
    createGain() { return node(); }
    createOscillator() { return node(); }
    createBiquadFilter() { return node(); }
    createBuffer() { return node(); }
    createBufferSource() { return node(); }
}

const word = (value, length) => Array.from({ length }, (_, i) => (value >> (8 * (length - 1 - i))) & 0xff);
const chunk = (name, body) => [...name].map(c => c.charCodeAt(0)).concat(word(body.length, 4), body);
// One part, one crotchet of middle C at 120 crotchets a minute.
const MIDI = Uint8Array.from(chunk("MThd", [0, 1, 0, 1, 0, 96]).concat(chunk("MTrk",
    [0, 0xff, 0x51, 3, 0x07, 0xa1, 0x20, 0, 0x90, 60, 90, 96, 0x80, 60, 64, 0, 0xff, 0x2f, 0]))).buffer;

function button() {
    const handlers = [];
    return {
        textContent: "",
        addEventListener: (type, handler) => handlers.push(handler),
        click: () => handlers.forEach(handler => handler())
    };
}

function setUp({ delay = 0, firstBar = 1, lastBar = 8 } = {}) {
    const requests = [];
    const announced = [];
    const window = {
        AudioContext: FakeContext,
        setTimeout, clearTimeout, setInterval, clearInterval
    };
    const fetch = (url) => {
        requests.push(url);
        return new Promise(resolve => setTimeout(() => resolve({ ok: true, arrayBuffer: () => Promise.resolve(MIDI) }), delay));
    };
    new Function("window", "fetch", source)(window, fetch);
    const data = { firstBar, lastBar, midi: { base: "/midi", parts: [{ index: 0 }], voices: [{ parts: [0] }] } };
    const controls = {
        play: button(), playAll: button(), playRange: button(),
        status: { textContent: "" },
        announce: (text) => announced.push(text),
        rangeLabel: (start, end) => (start === end ? "bar " + start : "bars " + start + " to " + end),
        chosenRange: () => ({ start: 2, end: 3 })
    };
    const player = window.TalkingScoresPlayer(data, controls);
    return { player, controls, requests, announced };
}

const pause = (ms) => new Promise(resolve => setTimeout(resolve, ms));

test("a quick load is answered with one announcement", async () => {
    const { player, controls, announced } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    await pause(50);
    assert.deepEqual(announced, ["Playing bars 1 to 2."]);
    assert.equal(player.sounding(), true);
    player.stop();
});

test("a slow load says it is loading before it plays", async () => {
    const { player, controls, announced } = setUp({ delay: 900 });
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    assert.match(controls.status.textContent, /^Loading bars 1 to 2/);
    await pause(1100);
    player.stop();
    assert.deepEqual(announced, ["Loading bars 1 to 2.", "Playing bars 1 to 2."]);
});

test("a stop during a load says nothing about loading", async () => {
    const { player, controls, announced } = setUp({ delay: 600 });
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    player.stop(true);
    await pause(800);
    assert.deepEqual(announced, ["Playback stopped. Bars 1 to 2 ready to play."]);
});

test("a group of the whole score follows its repeats", async () => {
    const { player, controls, requests } = setUp();
    player.groupChanged({ start: 1, end: 8 });
    controls.play.click();
    await pause(20);
    assert.deepEqual(requests, ["/midi?start=1&end=8&repeats=1"]);
    player.stop();
});

test("a shorter group is played as written", async () => {
    const { player, controls, requests } = setUp();
    player.groupChanged({ start: 1, end: 4 });
    controls.play.click();
    await pause(20);
    assert.deepEqual(requests, ["/midi?start=1&end=4"]);
    player.stop();
});

test("whole-score playback can be stopped from outside its button", async () => {
    const { player, controls, announced } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.playAll.click();
    await pause(20);
    assert.equal(player.sounding(), true);
    player.stop(true);
    assert.equal(player.sounding(), false);
    assert.equal(announced.at(-1), "Playback stopped. Bars 1 to 2 ready to play.");
});

test("the typed bars play again while they are already playing", async () => {
    const { player, requests } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    player.playChosen();
    await pause(20);
    player.playChosen();
    await pause(20);
    assert.equal(player.sounding(), true);
    assert.deepEqual(requests, ["/midi?start=2&end=3"]);
    player.stop();
});
