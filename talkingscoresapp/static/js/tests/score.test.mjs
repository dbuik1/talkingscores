/* The talking score page's groups, Go to bar and the bars typed for playback,
   run against a stand-in document: run with `node --test talkingscoresapp/static/js/tests`. */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build, createDocument } from "./fake-dom.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "..", "score.js"), "utf8");

// A pickup bar, then bars 1 to 5 as printed, where the two halves of a repeat
// ending both print 4: counted bars 4 and 5.
const PRINTED = { 0: "0", 1: "1", 2: "2", 3: "3", 4: "4", 5: "4", 6: "5" };
const DATA = {
    firstBar: 0, lastBar: 6, pickupBar: 0, totalBars: 6,
    firstPrintedBar: 1, lastPrintedBar: 5, barsPerGroup: 2,
    midi: { base: "/midi", parts: [{ index: 0 }], voices: [{ parts: [0] }] }
};

function setUp() {
    const document = createDocument();
    const bars = Object.entries(PRINTED).map(([counted, printed]) =>
        ["div", { class: "bar", id: "bar-" + counted, "data-bar": counted, "data-printed": printed },
            [["h3", {}, ["Bar " + printed]]]]);
    [
        ["script", { id: "score-data", type: "application/json" }, [JSON.stringify(DATA)]],
        ["p", { id: "reader-live" }],
        ["div", { id: "toolbar", hidden: true }, [
            ["a", { id: "position", href: "#score" }],
            ["button", { id: "previous-group" }],
            ["button", { id: "next-group" }],
            ["select", { id: "bars-per-group" }]
        ]],
        ["details", { id: "go-to" }, [
            ["input", { id: "goto-bar", value: "1" }],
            ["button", { id: "goto-go" }, ["Go to bar"]],
            ["p", { id: "goto-error" }],
            ["input", { id: "range-start", value: "1" }],
            ["input", { id: "range-end", value: "1" }],
            ["button", { id: "play-range" }, [["span", { class: "label" }, ["Play these bars"]]]],
            ["p", { id: "range-error" }]
        ]],
        ["button", { id: "read-aloud", hidden: true }, [["span", { class: "label" }, ["Read aloud"]]]],
        ["button", { id: "play-group" }],
        ["button", { id: "play-whole-score" }],
        ["p", { id: "status-text" }],
        ["main", { id: "score" }, bars]
    ].forEach(spec => document.body.appendChild(build(document, spec)));
    document.getElementById("bars-per-group").options = ["1", "2", "4", "0"].map(value => ({ value }));

    const changes = [];
    let controls = null;
    const storage = new Map();
    const window = {
        localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
        location: { hash: "", pathname: "/score", search: "", origin: "https://example.org" },
        history: { replaceState: () => {} },
        addEventListener: () => {},
        setTimeout: () => 0,
        clearTimeout: () => {},
        TalkingScoresSpeech: {
            available: () => true,
            create: () => ({ say: () => {}, cancel: () => {} }),
            deviceVoices: () => [],
            onVoicesChanged: () => {}
        },
        TalkingScoresPlayer: (data, given) => {
            controls = given;
            return {
                groupChanged: group => changes.push({ start: group.start, end: group.end }),
                sounding: () => false, stop: () => {}, playChosen: () => {}
            };
        }
    };
    new Function("window", "document", "navigator", "fetch", source)(window, document, {}, undefined);
    document.dispatch("DOMContentLoaded");
    const byId = id => document.getElementById(id);
    return { document, byId, controls, changes, current: () => changes.at(-1) };
}

function chosen(page, from, to) {
    page.byId("range-start").value = String(from);
    page.byId("range-end").value = String(to);
    return page.controls.chosenRange();
}

test("the pickup bar is a group of its own and the page opens on it", () => {
    const page = setUp();
    assert.deepEqual(page.current(), { start: 0, end: 0 });
    assert.equal(page.byId("position").textContent, "Pickup bar");
    const headings = page.byId("score").querySelectorAll("section h2 .group-toggle").map(h => h.textContent);
    assert.deepEqual(headings, ["Pickup bar", "Bars 1 to 2", "Bars 3 to 4", "Bars 4 to 5"]);
});

test("the whole score is one group with the pickup bar in it", () => {
    const page = setUp();
    const select = page.byId("bars-per-group");
    select.value = "0";
    select.dispatch("change");
    assert.deepEqual(page.current(), { start: 0, end: 6 });
    assert.equal(page.byId("score").querySelectorAll("section").length, 1);
});

test("a printed number shared by two bars runs a range from the first to the second", () => {
    const page = setUp();
    assert.deepEqual(chosen(page, 4, 4), { start: 4, end: 5 });
    assert.deepEqual(chosen(page, 1, 5), { start: 1, end: 6 });
    assert.equal(page.byId("range-error").textContent, "");
});

test("a last bar before the first names the first bar", () => {
    const page = setUp();
    assert.equal(chosen(page, 3, 2), null);
    assert.equal(page.byId("range-error").textContent, "Enter a last bar of 3 or later.");
    assert.equal(page.byId("range-end").getAttribute("aria-invalid"), "true");
    assert.equal(page.byId("range-start").getAttribute("aria-invalid"), null);
});

test("a bar outside the score names the bars there are", () => {
    const page = setUp();
    assert.equal(chosen(page, 9, 9), null);
    assert.equal(page.byId("range-error").textContent, "Enter a first bar from 1 to 5.");
    assert.equal(page.byId("range-start").getAttribute("aria-invalid"), "true");
    assert.equal(chosen(page, 1, 9), null);
    assert.equal(page.byId("range-error").textContent, "Enter a last bar from 1 to 5.");
    assert.equal(page.byId("range-end").getAttribute("aria-invalid"), "true");
    assert.equal(page.byId("range-start").getAttribute("aria-invalid"), null);
});

test("Go to bar opens the first of two bars that print the same number", () => {
    const page = setUp();
    page.byId("goto-bar").value = "4";
    page.byId("goto-go").click();
    assert.deepEqual(page.current(), { start: 3, end: 4 });
    assert.equal(page.document.activeElement, page.byId("bar-4").querySelector("h3"));
    page.byId("goto-bar").value = "5";
    page.byId("goto-go").click();
    assert.deepEqual(page.current(), { start: 5, end: 6 });
    assert.equal(page.byId("position").textContent, "Bars 4 to 5 of 5");
});

test("Go to bar with a number outside the score says which numbers there are", () => {
    const page = setUp();
    page.byId("goto-bar").value = "9";
    page.byId("goto-go").click();
    assert.equal(page.byId("goto-error").textContent, "Enter a bar number from 1 to 5.");
    assert.equal(page.byId("goto-bar").getAttribute("aria-invalid"), "true");
    assert.deepEqual(page.current(), { start: 0, end: 0 });
});

test("moving to another group clears an error about the bar typed before", () => {
    const page = setUp();
    page.byId("goto-bar").value = "9";
    page.byId("goto-go").click();
    assert.equal(chosen(page, 9, 9), null);
    page.document.activeElement = null;
    page.byId("next-group").click();
    assert.equal(page.byId("goto-bar").value, "1");
    assert.equal(page.byId("goto-error").textContent, "");
    assert.equal(page.byId("goto-bar").getAttribute("aria-invalid"), null);
    assert.equal(page.byId("range-error").textContent, "");
    assert.equal(page.byId("range-start").getAttribute("aria-invalid"), null);
});

test("playing the bars typed stops Read aloud, and bars that cannot play leave it going", () => {
    const page = setUp();
    const label = () => page.byId("read-aloud").querySelector(".label").textContent;
    page.byId("read-aloud").click();
    assert.equal(label(), "Stop reading");
    assert.equal(chosen(page, 9, 9), null);
    assert.equal(label(), "Stop reading");
    assert.deepEqual(chosen(page, 1, 2), { start: 1, end: 2 });
    assert.equal(label(), "Read aloud");
});
