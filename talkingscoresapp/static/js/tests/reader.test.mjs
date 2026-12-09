/* The reading page's text and shortcut helpers: run with `node --test talkingscoresapp/static/js/tests`. */
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const source = fs.readFileSync(path.join(here, "..", "score.js"), "utf8");
const root = {
    classList: { add() {}, toggle() {} },
    getAttribute: () => null,
    setAttribute() {},
    removeAttribute() {}
};
const page = { documentElement: root, addEventListener() {} };
const scope = { localStorage: { getItem: () => null, setItem() {} } };
new Function("window", "document", source)(scope, page);
const { readableText, typingIn, shortcutFor } = scope.TalkingScoresReader;

function text(value) {
    return { nodeType: 3, textContent: value };
}

function element(tagName, children = [], attributes = {}) {
    return {
        nodeType: 1,
        tagName,
        childNodes: children,
        classList: { contains: (name) => (attributes.class || "").split(" ").includes(name) },
        getAttribute: (name) => attributes[name] ?? null
    };
}

test("a word in an inline element is followed by its comma, not a space", () => {
    const item = element("LI", [element("EM", [text("piano")]), text(", quaver high C sharp")]);
    assert.equal(readableText(item).trim(), "piano, quaver high C sharp");
});

test("a span of notes runs on with the text after it", () => {
    const item = element("LI", [element("B", [text("Beat 1")]), text(" "),
        element("SPAN", [element("SPAN", [text("crotchet")], { class: "rhythm" }), text(", mid C")], { class: "notes" })]);
    assert.equal(readableText(item).replace(/\s+/g, " ").trim(), "Beat 1 crotchet, mid C");
});

test("block elements are kept apart by a space", () => {
    const bar = element("DIV", [element("P", [text("Key change")]), element("P", [text("Same as bar 1")])]);
    assert.equal(readableText(bar).replace(/\s+/g, " ").trim(), "Key change Same as bar 1");
});

test("hidden text is left out", () => {
    const item = element("LI", [element("SPAN", [text("icon")], { "aria-hidden": "true" }), text("minim")]);
    assert.equal(readableText(item).trim(), "minim");
});

const plain = { ctrlKey: false, metaKey: false, shiftKey: false, altKey: false };
const alt = (code) => ({ ...plain, altKey: true, code, key: code.slice(3).toLowerCase() });
const escape = { ...plain, key: "Escape", code: "Escape" };

test("Alt+L stops playback started by any button", () => {
    assert.equal(shortcutFor(alt("KeyL"), { playing: true, sounding: true, typing: false }), "stop");
});

test("Alt+L plays the open group when nothing is playing", () => {
    assert.equal(shortcutFor(alt("KeyL"), { playing: false, sounding: false, typing: false }), "play");
});

test("Alt+L plays the group over reading aloud that plays no bars", () => {
    assert.equal(shortcutFor(alt("KeyL"), { playing: false, sounding: true, typing: false }), "play");
});

test("Escape stops playback or reading aloud", () => {
    assert.equal(shortcutFor(escape, { playing: true, sounding: true, typing: false }), "stop");
    assert.equal(shortcutFor(escape, { playing: false, sounding: true, typing: false }), "stop");
});

test("Escape is left alone in a text field and when nothing sounds", () => {
    assert.equal(shortcutFor(escape, { playing: true, sounding: true, typing: true }), null);
    assert.equal(shortcutFor(escape, { playing: false, sounding: false, typing: false }), null);
});

test("other Alt letters keep their commands and modifiers turn them off", () => {
    const idle = { playing: false, sounding: false, typing: false };
    assert.equal(shortcutFor(alt("KeyN"), idle), "next");
    assert.equal(shortcutFor(alt("KeyP"), idle), "previous");
    assert.equal(shortcutFor(alt("KeyR"), idle), "read");
    assert.equal(shortcutFor(alt("KeyG"), idle), "goto");
    assert.equal(shortcutFor({ ...alt("KeyN"), ctrlKey: true }, idle), null);
    assert.equal(shortcutFor({ ...plain, code: "KeyN", key: "n" }, idle), null);
});

test("text fields keep Escape and buttons do not", () => {
    assert.equal(typingIn({ tagName: "INPUT", type: "number" }), true);
    assert.equal(typingIn({ tagName: "INPUT", type: "search" }), true);
    assert.equal(typingIn({ tagName: "SELECT" }), true);
    assert.equal(typingIn({ tagName: "INPUT", type: "checkbox" }), false);
    assert.equal(typingIn({ tagName: "BUTTON" }), false);
    assert.equal(typingIn({ tagName: "H2" }), false);
});
