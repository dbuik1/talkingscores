/* A small stand-in for the browser's document, enough to run score.js under node.
   Selectors cover tags, ids, classes, attributes and descendants; anything else
   throws, so a test never passes on a selector that silently matched nothing. */

class Text {
    constructor(text) {
        this.nodeType = 3;
        this.textContent = text;
        this.parentNode = null;
    }
}

class ClassList {
    constructor(element) { this.element = element; }
    get names() { return (this.element.getAttribute("class") || "").split(/\s+/).filter(Boolean); }
    set names(list) { this.element.setAttribute("class", list.join(" ")); }
    contains(name) { return this.names.includes(name); }
    add(name) { if (!this.contains(name)) { this.names = this.names.concat(name); } }
    remove(name) { this.names = this.names.filter(n => n !== name); }
    toggle(name, force) {
        const on = force === undefined ? !this.contains(name) : Boolean(force);
        if (on) { this.add(name); } else { this.remove(name); }
        return on;
    }
}

function parseCompound(text) {
    const compound = { tag: null, id: null, classes: [], attributes: [] };
    const pattern = /^([a-zA-Z][\w-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=(["'])(.*?)\5)?\]/y;
    let at = 0;
    while (at < text.length) {
        pattern.lastIndex = at;
        const match = pattern.exec(text);
        if (!match || (match[1] && at !== 0)) {
            throw new Error("fake-dom cannot match the selector " + JSON.stringify(text));
        }
        if (match[1]) { compound.tag = match[1].toUpperCase(); }
        if (match[2]) { compound.id = match[2]; }
        if (match[3]) { compound.classes.push(match[3]); }
        if (match[4]) { compound.attributes.push([match[4], match[6]]); }
        at = pattern.lastIndex;
    }
    return compound;
}

function matchesCompound(element, compound) {
    return (!compound.tag || element.tagName === compound.tag)
        && (!compound.id || element.id === compound.id)
        && compound.classes.every(name => element.classList.contains(name))
        && compound.attributes.every(([name, value]) => element.hasAttribute(name)
            && (value === undefined || element.getAttribute(name) === value));
}

function matchesChain(element, chain) {
    if (!matchesCompound(element, chain[chain.length - 1])) {
        return false;
    }
    let rest = chain.slice(0, -1);
    let ancestor = element.parentNode;
    while (rest.length && ancestor && ancestor.nodeType === 1) {
        if (matchesCompound(ancestor, rest[rest.length - 1])) {
            rest = rest.slice(0, -1);
        }
        ancestor = ancestor.parentNode;
    }
    return rest.length === 0;
}

function parseSelector(selector) {
    return selector.split(",").map(part => part.trim().split(/\s+/).map(parseCompound));
}

class Element {
    constructor(document, tagName) {
        this.ownerDocument = document;
        this.nodeType = 1;
        this.tagName = tagName.toUpperCase();
        this.attributes = new Map();
        this.childNodes = [];
        this.parentNode = null;
        this.listeners = {};
        this.classList = new ClassList(this);
        this.hidden = false;
        this.tabIndex = 0;
        this.value = "";
    }
    get id() { return this.getAttribute("id") || ""; }
    set id(value) { this.setAttribute("id", value); }
    get className() { return this.getAttribute("class") || ""; }
    set className(value) { this.setAttribute("class", value); }
    get children() { return this.childNodes.filter(node => node.nodeType === 1); }
    getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
    setAttribute(name, value) { this.attributes.set(name, String(value)); }
    removeAttribute(name) { this.attributes.delete(name); }
    hasAttribute(name) { return this.attributes.has(name); }
    appendChild(node) {
        if (node.parentNode) {
            node.parentNode.childNodes = node.parentNode.childNodes.filter(child => child !== node);
        }
        node.parentNode = this;
        this.childNodes.push(node);
        return node;
    }
    get textContent() { return this.childNodes.map(node => node.textContent).join(""); }
    set textContent(text) {
        this.childNodes.forEach(node => { node.parentNode = null; });
        this.childNodes = text === "" ? [] : [new Text(String(text))];
        this.childNodes.forEach(node => { node.parentNode = this; });
    }
    // Markup is kept as written and never parsed: the pages only set it to icons.
    set innerHTML(markup) { this.textContent = ""; this.markup = markup; }
    get innerHTML() { return this.markup || ""; }
    descendants() {
        return this.children.flatMap(child => [child].concat(child.descendants()));
    }
    querySelectorAll(selector) {
        const chains = parseSelector(selector);
        return this.descendants().filter(element => chains.some(chain => matchesChain(element, chain)));
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    closest(selector) {
        const chains = parseSelector(selector);
        for (let node = this; node && node.nodeType === 1; node = node.parentNode) {
            if (chains.some(chain => matchesChain(node, chain))) {
                return node;
            }
        }
        return null;
    }
    addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
    dispatch(type, fields = {}) {
        const event = Object.assign({ type, target: this, defaultPrevented: false,
            preventDefault() { this.defaultPrevented = true; } }, fields);
        (this.listeners[type] || []).forEach(handler => handler(event));
        return event;
    }
    click() { return this.dispatch("click"); }
    focus() { this.ownerDocument.activeElement = this; }
    select() {}
    scrollIntoView() {}
}

export function createDocument() {
    const document = {
        nodeType: 9,
        listeners: {},
        readyState: "loading",
        activeElement: null,
        createElement: (tag) => new Element(document, tag),
        createTextNode: (text) => new Text(text),
        addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); },
        dispatch(type, fields = {}) {
            const event = Object.assign({ type, target: document, preventDefault() {} }, fields);
            (this.listeners[type] || []).forEach(handler => handler(event));
        },
        getElementById: (id) => [document.documentElement].concat(document.documentElement.descendants())
            .find(element => element.id === id) || null,
        querySelector: (selector) => document.documentElement.querySelector(selector),
        querySelectorAll: (selector) => document.documentElement.querySelectorAll(selector)
    };
    document.documentElement = new Element(document, "html");
    document.body = document.documentElement.appendChild(new Element(document, "body"));
    return document;
}

/* Builds elements from [tag, attributes, children] lists; a string child is text. */
export function build(document, spec) {
    if (typeof spec === "string") {
        return document.createTextNode(spec);
    }
    const [tag, attributes = {}, children = []] = spec;
    const element = document.createElement(tag);
    Object.entries(attributes).forEach(([name, value]) => {
        if (name === "value" || name === "hidden" || name === "open") {
            element[name] = value;
        } else {
            element.setAttribute(name, value);
        }
    });
    children.forEach(child => element.appendChild(build(document, child)));
    return element;
}
