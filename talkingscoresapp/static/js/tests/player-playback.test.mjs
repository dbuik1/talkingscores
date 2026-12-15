/* Play these bars, the Stop playback label, a late download and Repeat playback,
   with the audio clock and each download under the test's control: run with
   `node --test talkingscoresapp/static/js/tests`. */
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

const word = (value, length) => Array.from({ length }, (_, i) => (value >> (8 * (length - 1 - i))) & 0xff);
const chunk = (name, body) => [...name].map(c => c.charCodeAt(0)).concat(word(body.length, 4), body);
// One part, one crotchet of middle C at 120 crotchets a minute: half a second.
const MIDI = Uint8Array.from(chunk("MThd", [0, 1, 0, 1, 0, 96]).concat(chunk("MTrk",
    [0, 0xff, 0x51, 3, 0x07, 0xa1, 0x20, 0, 0x90, 60, 90, 96, 0x80, 60, 64, 0, 0xff, 0x2f, 0]))).buffer;

function button(text) {
    const handlers = [];
    const label = { textContent: text };
    return {
        label,
        querySelector: (selector) => (selector === ".label" ? label : null),
        addEventListener: (type, handler) => handlers.push(handler),
        click: () => handlers.forEach(handler => handler())
    };
}

// Each download waits until the test answers it, in whatever order the test chooses.
function setUp({ repeat = false, timers = { setTimeout, clearTimeout } } = {}) {
    const downloads = [];
    const announced = [];
    const ticks = [];
    let context = null;
    class FakeContext {
        constructor() {
            context = this;
            this.currentTime = 0;
            this.state = "running";
            this.destination = node();
        }
        resume() { return Promise.resolve(); }
        createDynamicsCompressor() { return node(); }
        createGain() { return node(); }
        createOscillator() { return node(); }
        createBiquadFilter() { return node(); }
        createBuffer() { return node(); }
        createBufferSource() { return node(); }
    }
    const window = {
        AudioContext: FakeContext,
        setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout,
        setInterval: (tick) => ticks.push(tick),
        clearInterval: () => {}
    };
    const fetch = (url) => new Promise((resolve, reject) => {
        downloads.push({
            url,
            send: () => resolve({ ok: true, arrayBuffer: () => Promise.resolve(MIDI) }),
            refuse: () => resolve({ ok: false }),
            lose: () => reject(new TypeError("network"))
        });
    });
    new Function("window", "fetch", source)(window, fetch);
    const data = { firstBar: 1, lastBar: 8, midi: { base: "/midi", parts: [{ index: 0 }], voices: [{ parts: [0] }] } };
    const controls = {
        play: button("Play this group"), playAll: button("Play the whole score"), playRange: button("Play these bars"),
        repeat: { checked: repeat, addEventListener: () => {} },
        status: { textContent: "" },
        announce: (text) => announced.push(text),
        rangeLabel: (start, end) => (start === end ? "bar " + start : "bars " + start + " to " + end),
        chosenRange: () => ({ start: 2, end: 3 })
    };
    const player = window.TalkingScoresPlayer(data, controls);
    const audio = {
        // Moves the audio clock on and runs the scheduler, as the browser's timer would.
        advance(seconds) {
            context.currentTime += seconds;
            ticks.at(-1)();
        }
    };
    return { player, controls, downloads, announced, audio };
}

const settled = () => new Promise(resolve => setTimeout(resolve, 0));

// Timers that fire only when the test moves the clock on.
function manualTimers() {
    let now = 0;
    let next = 1;
    const waiting = new Map();
    return {
        setTimeout: (run, delay) => { waiting.set(next, { run, at: now + (delay || 0) }); return next++; },
        clearTimeout: (id) => waiting.delete(id),
        advance(ms) {
            const until = now + ms;
            for (;;) {
                const due = [...waiting].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
                if (!due) {
                    break;
                }
                waiting.delete(due[0]);
                now = due[1].at;
                due[1].run();
            }
            now = until;
        }
    };
}

test("a slow download is announced, then announced again while it is still loading", async () => {
    const timers = manualTimers();
    const { player, controls, downloads, announced } = setUp({ timers });
    player.groupChanged({ start: 1, end: 2 });
    controls.playRange.click();
    timers.advance(500);
    assert.deepEqual(announced, []);
    timers.advance(200);
    assert.deepEqual(announced, ["Loading bars 2 to 3."]);
    timers.advance(4000);
    assert.deepEqual(announced, ["Loading bars 2 to 3.", "Still loading bars 2 to 3."]);
    downloads[0].send();
    await settled();
    assert.equal(announced.at(-1), "Playing bars 2 to 3.");
    timers.advance(10000);
    assert.equal(announced.at(-1), "Playing bars 2 to 3.");
});

test("Play these bars plays the bars typed and becomes Stop playback", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.playRange.click();
    assert.deepEqual(downloads.map(d => d.url), ["/midi?start=2&end=3"]);
    downloads[0].send();
    await settled();
    assert.equal(controls.status.textContent, "Playing bars 2 to 3.");
    assert.equal(controls.playRange.label.textContent, "Stop playback");
    assert.equal(controls.play.label.textContent, "Play this group");
    assert.equal(controls.playAll.label.textContent, "Play the whole score");

    controls.playRange.click();
    assert.equal(player.sounding(), false);
    assert.equal(controls.playRange.label.textContent, "Play these bars");
    assert.equal(controls.status.textContent, "Playback stopped. Bars 1 to 2 ready to play.");
});

test("the group's own button becomes Stop playback while its group plays", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    assert.equal(controls.play.label.textContent, "Stop playback");
    assert.equal(controls.playRange.label.textContent, "Play these bars");
    downloads[0].send();
    await settled();
    controls.play.click();
    assert.equal(controls.play.label.textContent, "Play this group");
});

test("bars typed for playback play on when the reader moves to another group", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.playRange.click();
    downloads[0].send();
    await settled();
    player.groupChanged({ start: 3, end: 4 });
    assert.equal(player.sounding(), true);
    assert.equal(controls.status.textContent, "Playing bars 2 to 3.");
});

test("a group's own playback stops when the reader moves to another group", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    downloads[0].send();
    await settled();
    player.groupChanged({ start: 3, end: 4 });
    assert.equal(player.sounding(), false);
    assert.equal(controls.status.textContent, "Playback stopped. Bars 3 to 4 ready to play.");
});

test("a download that arrives after a newer request is not played", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    controls.playRange.click();
    assert.deepEqual(downloads.map(d => d.url), ["/midi?start=1&end=2", "/midi?start=2&end=3"]);

    downloads[0].send();
    await settled();
    assert.equal(controls.status.textContent, "Loading bars 2 to 3.");

    downloads[1].send();
    await settled();
    assert.equal(controls.status.textContent, "Playing bars 2 to 3.");
});

test("a refused or lost download says what to do, and the range can be asked for again", async () => {
    const { player, controls, downloads } = setUp();
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    downloads[0].refuse();
    await settled();
    assert.equal(controls.status.textContent, "The audio for bars 1 to 2 did not load. Reload the page and try again.");
    controls.play.click();
    assert.equal(downloads.length, 2);
    downloads[1].lose();
    await settled();
    assert.equal(controls.status.textContent, "The audio for bars 1 to 2 did not arrive. Check your connection and press Play this group again.");
});

test("playing a range once ends at its last bar with Repeat playback on", async () => {
    const { player, downloads, audio } = setUp({ repeat: true });
    player.groupChanged({ start: 1, end: 2 });
    let finished = null;
    player.playOnce({ start: 2, end: 2 }).then(result => { finished = result; });
    downloads[0].send();
    await settled();
    assert.equal(player.sounding(), true);
    audio.advance(5);
    await settled();
    assert.equal(finished, true);
    assert.equal(player.sounding(), false);
});

test("Repeat playback starts a group again at its end", async () => {
    const { player, controls, downloads, audio } = setUp({ repeat: true });
    player.groupChanged({ start: 1, end: 2 });
    controls.play.click();
    downloads[0].send();
    await settled();
    audio.advance(5);
    assert.equal(player.sounding(), true);
    assert.equal(controls.status.textContent, "Playing bars 1 to 2.");
    player.stop();
});
