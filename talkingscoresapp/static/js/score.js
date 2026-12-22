/* Score reader behaviour: one open group of bars, a toolbar to move between groups,
   reading settings kept on this device, and playback of the open group.
   Without this file every group renders open and the toolbar stays hidden. */
(function () {
    "use strict";

    var STORAGE_KEY = "talkingscores.reader";
    var REMEMBERED_SCORES = 40;
    var root = document.documentElement;
    var pageTheme = root.getAttribute("data-theme");
    var prefs = loadPrefs();

    // Applied before the body is parsed so the page paints in the saved size and colours.
    root.classList.add("js");
    applyAppearance(prefs);

    function loadPrefs() {
        try {
            var stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "{}");
            return stored && typeof stored === "object" ? stored : {};
        } catch (error) {
            return {};
        }
    }

    function savePrefs() {
        try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
        } catch (error) {
            // Private windows and blocked storage fall back to this visit only.
        }
    }

    function stacked(settings) {
        return Boolean(settings.stack) || settings.size === "xlarge";
    }

    // A saved choice wins; a downloaded page's own colours come next; otherwise the system setting.
    function effectiveTheme(settings) {
        var theme = settings.theme;
        if (theme === "light" || theme === "dark" || theme === "contrast" || theme === "system") {
            return theme;
        }
        return pageTheme || "system";
    }

    function applyAppearance(settings) {
        var size = settings.size;
        if (size === "large" || size === "xlarge" || size === "browser") {
            root.setAttribute("data-size", size);
        } else {
            root.removeAttribute("data-size");
        }
        root.classList.toggle("stack", stacked(settings));
        if ((size === "large" || size === "xlarge") && settings.interface !== false) {
            root.setAttribute("data-interface", size);
        } else {
            root.removeAttribute("data-interface");
        }
        root.classList.toggle("pin-controls", settings.pin !== false);
        var theme = effectiveTheme(settings);
        if (theme === "system") {
            root.removeAttribute("data-theme");
        } else {
            root.setAttribute("data-theme", theme);
        }
    }

    // Inline elements run on with the words around them, so a word in <em> is
    // followed by its comma rather than by a space and then the comma.
    var INLINE = /^(A|ABBR|B|CODE|EM|I|MARK|S|SMALL|SPAN|STRONG|SUB|SUP|U)$/;

    // Text as a reader would meet it: closed details contribute their summary only.
    function readableText(node) {
        if (node.nodeType === 3) {
            return node.textContent;
        }
        if (node.nodeType !== 1 || node.classList.contains("endline") || node.getAttribute("aria-hidden") === "true") {
            return "";
        }
        if (node.tagName === "DETAILS" && !node.open) {
            var summary = node.querySelector("summary");
            return summary ? readableText(summary) + " " : "";
        }
        var text = "";
        Array.prototype.forEach.call(node.childNodes, function (child) {
            text += readableText(child);
        });
        return INLINE.test(node.tagName) ? text : text + " ";
    }

    // Typing in these keeps Escape for the field itself, such as clearing a search box.
    function typingIn(element) {
        if (!element || !element.tagName) {
            return false;
        }
        if (element.isContentEditable || element.tagName === "TEXTAREA" || element.tagName === "SELECT") {
            return true;
        }
        if (element.tagName !== "INPUT") {
            return false;
        }
        return ["checkbox", "radio", "button", "submit", "reset", "range", "file", "image", "color"]
            .indexOf((element.type || "text").toLowerCase()) === -1;
    }

    // The command a key press asks for on the reading page, or null for none.
    // Alt+L stops whatever is playing, whichever button started it, and starts
    // the open group only when nothing is playing.
    function shortcutFor(event, state) {
        if (event.ctrlKey || event.metaKey || event.shiftKey) {
            return null;
        }
        if (event.key === "Escape" && !event.altKey) {
            return state.sounding && !state.typing ? "stop" : null;
        }
        if (!event.altKey) {
            return null;
        }
        switch (event.code) {
        case "KeyN": return "next";
        case "KeyP": return "previous";
        case "KeyR": return "read";
        case "KeyL": return state.playing ? "stop" : "play";
        case "KeyG": return "goto";
        default: return null;
        }
    }

    window.TalkingScoresReader = { readableText: readableText, typingIn: typingIn, shortcutFor: shortcutFor };

    document.addEventListener("DOMContentLoaded", function () {
        var dataNode = document.getElementById("score-data");
        if (!dataNode) {
            return;
        }
        var data = JSON.parse(dataNode.textContent);
        var scoreKey = data.key;
        var main = document.getElementById("score");
        var bars = main ? Array.prototype.slice.call(main.querySelectorAll(".bar")) : [];
        var toolbar = document.getElementById("toolbar");
        var gotoInput = document.getElementById("goto-bar");
        var gotoError = document.getElementById("goto-error");
        var position = document.getElementById("position");
        var perGroup = document.getElementById("bars-per-group");
        var contents = document.getElementById("contents-list");
        var live = document.getElementById("reader-live");
        var openAll = document.getElementById("open-all-groups");
        var clearLive = 0;
        var groups = [];
        var current = 0;
        var barsPerGroup = data.barsPerGroup;
        var player = null;

        function speechReady() {
            return Boolean(window.TalkingScoresSpeech && window.TalkingScoresSpeech.available());
        }

        wireSettings();
        wireShareLink();
        showListing();
        var printButton = document.getElementById("print-score");
        if (printButton) {
            printButton.addEventListener("click", function () { window.print(); });
        }
        // Chrome prints a closed details as its summary alone, so every one opens for the printer.
        window.addEventListener("beforeprint", function () {
            Array.prototype.forEach.call(document.querySelectorAll(".part details:not([open])"), function (details) {
                details.setAttribute("open", "");
                details.setAttribute("data-opened-for-print", "");
            });
        });
        window.addEventListener("afterprint", function () {
            Array.prototype.forEach.call(document.querySelectorAll("[data-opened-for-print]"), function (details) {
                details.removeAttribute("open");
                details.removeAttribute("data-opened-for-print");
            });
        });

        if (!bars.length) {
            return;
        }

        if (typeof prefs.barsPerGroup === "number" && perGroup && hasOption(perGroup, String(prefs.barsPerGroup))) {
            barsPerGroup = prefs.barsPerGroup;
        }
        if (perGroup) {
            perGroup.value = String(barsPerGroup);
        }

        function hasOption(select, value) {
            return Array.prototype.some.call(select.options, function (option) { return option.value === value; });
        }

        function barNumber(bar) {
            return parseInt(bar.getAttribute("data-bar"), 10);
        }

        // Bars are counted in the order they are written, so a number always reaches
        // one bar; what the page prints is what the reader sees and types, and both
        // halves of a repeat ending print the same number.
        var printedNumbers = {};
        var countedForPrinted = {};
        // Where two bars print one number, a range ending on it runs to the second.
        var lastCountedForPrinted = {};
        bars.forEach(function (bar) {
            var counted = barNumber(bar);
            var printed = bar.getAttribute("data-printed") || String(counted);
            printedNumbers[counted] = printed;
            var typed = parseInt(printed, 10);
            if (!isNaN(typed) && !(typed in countedForPrinted)) {
                countedForPrinted[typed] = counted;
            }
            if (!isNaN(typed)) {
                lastCountedForPrinted[typed] = counted;
            }
        });

        function printedNumber(counted) {
            return printedNumbers[counted] || String(counted);
        }

        // A pickup bar has no number to print, and a label such as "13, continued"
        // already holds a comma, so either end is named as a bar in its own right:
        // "Pickup bar to bar 4", "Bar 13 to bar 13, continued".
        function rangeLabel(start, end, capital) {
            var bar = capital ? "Bar " : "bar ";
            if (start === data.pickupBar && end === data.pickupBar) {
                return capital ? "Pickup bar" : "pickup bar";
            }
            if (start === end) {
                return bar + printedNumber(start);
            }
            if (start === data.pickupBar) {
                return (capital ? "Pickup bar" : "pickup bar") + " to bar " + printedNumber(end);
            }
            var first = printedNumber(start);
            var last = printedNumber(end);
            if (first.indexOf(",") >= 0 || last.indexOf(",") >= 0) {
                return bar + first + (first.indexOf(",") >= 0 ? "," : "") + " to bar " + last;
            }
            return (capital ? "Bars " : "bars ") + first + " to " + last;
        }

        // A size of 0 is the whole score: one group, the pickup bar included, so
        // headings and find reach every bar.
        function buildGroups(size) {
            var plan = [];
            var chunk = [];
            bars.forEach(function (bar) {
                var number = barNumber(bar);
                if (number === data.pickupBar && size > 0) {
                    plan.push([bar]);
                    return;
                }
                chunk.push(bar);
                if (chunk.length === size) {
                    plan.push(chunk);
                    chunk = [];
                }
            });
            if (chunk.length) {
                plan.push(chunk);
            }
            main.textContent = "";
            groups = plan.map(function (members, index) {
                var start = barNumber(members[0]);
                var end = barNumber(members[members.length - 1]);
                var section = document.createElement("section");
                section.className = "group";
                section.id = "group-" + start;
                var heading = document.createElement("h2");
                heading.tabIndex = -1;
                var toggle = document.createElement("button");
                toggle.type = "button";
                toggle.className = "group-toggle";
                toggle.setAttribute("aria-expanded", "false");
                toggle.setAttribute("aria-controls", section.id + "-body");
                toggle.innerHTML = '<svg class="chev" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>';
                toggle.appendChild(document.createTextNode(rangeLabel(start, end, true)));
                toggle.addEventListener("click", function () {
                    if (groups[index].open) {
                        setOpen(groups[index], false);
                        updateOpenAll();
                        return;
                    }
                    show(index, true);
                });
                heading.appendChild(toggle);
                var preview = document.createElement("span");
                preview.className = "prev";
                preview.setAttribute("aria-hidden", "true");
                fillPreview(preview, members[0]);
                heading.appendChild(preview);
                section.appendChild(heading);
                var body = document.createElement("div");
                body.className = "body";
                body.id = section.id + "-body";
                // The bars share one wrapper, which draws the closing barline
                // down the full height of the group.
                var barRun = document.createElement("div");
                barRun.className = "bars";
                members.forEach(function (bar) { barRun.appendChild(bar); });
                body.appendChild(barRun);
                // Find in page opens a closed group at the match and makes it the
                // current one; a browser without hidden="until-found" hides it fully.
                body.addEventListener("beforematch", function () { show(index, false); });
                section.appendChild(body);
                return {section: section, heading: heading, body: body, toggle: toggle, preview: preview, start: start, end: end, members: members, open: true};
            });
            groups.forEach(function (group, index) {
                var endline = document.createElement("div");
                endline.className = "endline";
                var text = document.createElement("p");
                var next = groups[index + 1];
                text.textContent = positionText(group) + (next ? " Next: " + rangeLabel(next.start, next.end, false) + "." : " This is the last group.");
                endline.appendChild(text);
                // The end of a group holds one key, Next group; Read next group
                // follows it as a line, drawn without a key face.
                if (next) {
                    var button = document.createElement("button");
                    button.type = "button";
                    button.className = "btn";
                    button.innerHTML = 'Next group<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M9 6l6 6-6 6"></path></svg>';
                    button.addEventListener("click", function () { show(index + 1, true); });
                    endline.appendChild(button);
                }
                if (next && speechReady()) {
                    var readNext = document.createElement("button");
                    readNext.type = "button";
                    readNext.className = "line-key";
                    readNext.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9z"></path><path d="M16 9a4 4 0 0 1 0 6"></path></svg>Read next group';
                    readNext.addEventListener("click", function () {
                        show(index + 1, true);
                        readAloud();
                    });
                    endline.appendChild(readNext);
                }
                group.body.appendChild(endline);
                main.appendChild(group.section);
            });
            // Every group starts closed; show() opens the one the reader is on.
            groups.forEach(function (group) { setOpen(group, false); });
            buildContents();
            sizePosition();
            if (openAll) {
                openAll.hidden = groups.length < 2;
            }
        }

        function setOpen(group, open) {
            group.open = open;
            group.section.classList.toggle("closed", !open);
            group.toggle.setAttribute("aria-expanded", open ? "true" : "false");
            if (open) {
                group.body.removeAttribute("hidden");
            } else {
                group.body.setAttribute("hidden", "until-found");
            }
        }

        function openCount() {
            return groups.filter(function (group) { return group.open; }).length;
        }

        // The key reads "Close all" once every group is open, and aria-expanded
        // follows the same state.
        function updateOpenAll() {
            if (!openAll) {
                return;
            }
            var allOpen = groups.length > 1 && openCount() === groups.length;
            openAll.textContent = allOpen ? "Close all" : "Open all";
            openAll.setAttribute("aria-expanded", allOpen ? "true" : "false");
        }

        // The opening of a closed group's first bar. A line that repeats an
        // earlier bar keeps its simile sign, and the no-break space before a
        // bar number survives the whitespace clean-up.
        function fillPreview(preview, bar) {
            preview.textContent = "";
            var first = bar.querySelector(".same, .beats li");
            if (!first) {
                return;
            }
            var text = readableText(first).replace(/[^\S\u00a0]+/g, " ").trim();
            var label = bar.querySelector(".part .label");
            var lead = label ? label.textContent.trim() + ": " : "";
            var room = 70 - lead.length;
            if (text.length > room) {
                text = text.slice(0, room - 1).replace(/\s\S*$/, "") + "…";
            }
            preview.appendChild(document.createTextNode(lead));
            var words = document.createElement("span");
            if (first.classList.contains("simile")) {
                words.className = "simile";
            }
            words.textContent = text;
            preview.appendChild(words);
        }

        // Counted against the last number the page prints, the number a reader can
        // type, so the last group never reads as "Bar 24 of 25".
        function positionText(group) {
            if (group.start === data.pickupBar && group.end === data.pickupBar) {
                return "Pickup bar.";
            }
            if (groups.length === 1) {
                return "The whole score, " + rangeLabel(group.start, group.end, false) + ".";
            }
            return rangeLabel(group.start, group.end, true) + " of " + data.lastPrintedBar + ".";
        }

        // The position label is held at the width of the longest position in the
        // score, in em so it grows with larger buttons, and the keys either side of
        // it stay put from group to group. Only the longest few labels are laid out.
        function sizePosition() {
            var label = position && position.querySelector(".pos-text");
            if (!label || !toolbar || toolbar.hidden || !groups.length) {
                return;
            }
            var texts = groups.map(function (group) { return positionText(group).replace(/\.$/, ""); });
            var longest = Math.max.apply(null, texts.map(function (text) { return text.length; }));
            var shown = label.textContent;
            var widest = 0;
            label.style.minWidth = "";
            texts.filter(function (text, i) {
                return text.length >= longest - 1 && texts.indexOf(text) === i;
            }).slice(0, 6).forEach(function (text) {
                label.textContent = text;
                widest = Math.max(widest, label.getBoundingClientRect().width);
            });
            label.textContent = shown;
            var size = parseFloat(window.getComputedStyle(label).fontSize) || 16;
            if (widest) {
                label.style.minWidth = (Math.ceil(widest) / size).toFixed(3) + "em";
            }
        }

        function buildContents() {
            if (!contents) {
                return;
            }
            contents.textContent = "";
            groups.forEach(function (group, index) {
                var item = document.createElement("li");
                var link = document.createElement("a");
                link.href = "#" + group.section.id;
                link.textContent = rangeLabel(group.start, group.end, true);
                link.addEventListener("click", function (event) {
                    event.preventDefault();
                    closeGoTo();
                    show(index, true);
                });
                item.appendChild(link);
                var preview = document.createElement("span");
                preview.className = "prev";
                preview.setAttribute("aria-hidden", "true");
                preview.innerHTML = group.preview.innerHTML;
                item.appendChild(preview);
                contents.appendChild(item);
            });
        }

        function setEnd(id, atEnd) {
            var button = document.getElementById(id);
            if (!button) {
                return;
            }
            if (atEnd) {
                button.setAttribute("aria-disabled", "true");
            } else {
                button.removeAttribute("aria-disabled");
            }
        }

        function show(index, focus, keepTyped, bar) {
            current = Math.max(0, Math.min(groups.length - 1, index));
            // With one group open, moving replaces it; with several open, the
            // reader opened them, so they stay open and the new one joins them.
            var single = openCount() <= 1;
            groups.forEach(function (group, i) {
                var here = i === current;
                group.section.classList.toggle("current", here);
                // A long score has one toggle per group, and tabbing back through
                // all of them to reach the toolbar costs more than it saves: the
                // contents list, Previous, Next, Open all and the bar box all reach a group.
                group.toggle.tabIndex = -1;
                if (here || single) {
                    setOpen(group, here || (group.open && !single));
                }
            });
            updateOpenAll();
            var group = groups[current];
            // Previous and Next stay focusable at the ends, so a press still says
            // "This is the first group" rather than doing nothing.
            setEnd("previous-group", current === 0);
            setEnd("next-group", current === groups.length - 1);
            if (reading && reading.group !== group) {
                stopReading(true);
            }
            if (position) {
                var positionLabel = position.querySelector(".pos-text") || position;
                positionLabel.textContent = positionText(group).replace(/\.$/, "");
                position.href = "#" + group.section.id;
            }
            if (gotoInput && !keepTyped) {
                var printed = parseInt(printedNumber(group.start), 10);
                gotoInput.value = String(isNaN(printed) ? group.start : printed);
                clearFieldError(gotoInput, gotoError);
            }
            var rangeStart = document.getElementById("range-start");
            var rangeEnd = document.getElementById("range-end");
            if (rangeStart && rangeEnd && document.activeElement !== rangeStart && document.activeElement !== rangeEnd) {
                rangeStart.value = String(parseInt(printedNumber(group.start), 10) || group.start);
                rangeEnd.value = String(parseInt(printedNumber(group.end), 10) || group.end);
                clearFieldError(rangeStart, document.getElementById("range-error"));
                clearFieldError(rangeEnd, document.getElementById("range-error"));
            }
            var barHeading = bar === undefined ? null : group.section.querySelector("#bar-" + bar + " h3");
            // The address names what has focus, so a copied link opens the same bar.
            var address = "#" + group.section.id;
            if (focus && barHeading) {
                address = "#bar-" + bar;
                barHeading.tabIndex = -1;
                barHeading.scrollIntoView({block: "start", behavior: reducedMotion() ? "auto" : "smooth"});
                barHeading.focus({preventScroll: true});
            } else if (focus) {
                group.section.scrollIntoView({block: "start", behavior: reducedMotion() ? "auto" : "smooth"});
                group.heading.focus({preventScroll: true});
            }
            if (focus && window.history && window.history.replaceState && window.location.hash !== address) {
                window.history.replaceState(null, "", address);
            }
            rememberPosition(group.start);
            if (midiLink) {
                midiLink.href = data.midi.base + "?start=" + group.start + "&end=" + group.end;
                midiLink.textContent = "Download " + rangeLabel(group.start, group.end, false) + " as MIDI";
            }
            if (player) {
                player.groupChanged(group);
            }
        }

        // An error describes the number that was typed, so it goes once the page
        // puts another number in the box.
        function clearFieldError(input, error) {
            error.textContent = "";
            input.removeAttribute("aria-invalid");
        }

        function rememberPosition(start) {
            if (!scoreKey) {
                return;
            }
            var positions = prefs.positions && typeof prefs.positions === "object" ? prefs.positions : {};
            delete positions[scoreKey];
            var keys = Object.keys(positions);
            while (keys.length >= REMEMBERED_SCORES) {
                delete positions[keys.shift()];
            }
            positions[scoreKey] = start;
            prefs.positions = positions;
            savePrefs();
        }

        function reducedMotion() {
            return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        }

        function groupIndexForBar(number) {
            for (var i = 0; i < groups.length; i += 1) {
                if (number >= groups[i].start && number <= groups[i].end) {
                    return i;
                }
            }
            return -1;
        }

        function goToTypedBar() {
            var typed = parseInt(gotoInput.value, 10);
            // A number typed here is the one printed on the page. Where two bars print
            // it, as the two halves of a repeat ending do, the first one is opened.
            var number = isNaN(typed) ? NaN : countedForPrinted[typed];
            var index = number === undefined || isNaN(number) ? -1 : groupIndexForBar(number);
            if (index < 0) {
                var message = "Enter a bar number from " + data.firstPrintedBar
                    + " to " + data.lastPrintedBar + ".";
                gotoError.textContent = message;
                gotoInput.setAttribute("aria-invalid", "true");
                if (document.activeElement === gotoInput) {
                    announce(message);
                } else {
                    gotoInput.focus();
                }
                return;
            }
            clearFieldError(gotoInput, gotoError);
            closeGoTo();
            show(index, true, true, number);
        }

        // The bar is open on screen once the reader has gone to it, so the panel
        // that took them there closes rather than standing between them and it.
        function closeGoTo() {
            var panel = document.getElementById("go-to");
            if (panel) {
                panel.open = false;
            }
        }

        function regroup(size) {
            var currentStart = groups.length ? groups[current].start : data.firstBar;
            barsPerGroup = size;
            buildGroups(size);
            show(Math.max(0, groupIndexForBar(currentStart)), false);
            announce(positionText(groups[current]));
            prefs.barsPerGroup = size;
            savePrefs();
        }

        function wire(id, event, handler) {
            var element = document.getElementById(id);
            if (element) {
                element.addEventListener(event, handler);
            }
            return element;
        }

        // Toolbar
        if (toolbar) {
            toolbar.hidden = false;
            wire("goto-go", "click", goToTypedBar);
            if (gotoInput) {
                gotoInput.addEventListener("keydown", function (event) {
                    if (event.key === "Enter") {
                        event.preventDefault();
                        goToTypedBar();
                    }
                });
            }
            wire("previous-group", "click", function () {
                if (current === 0) {
                    announce("This is the first group.");
                    return;
                }
                show(current - 1, true);
            });
            wire("next-group", "click", function () {
                if (current === groups.length - 1) {
                    announce("This is the last group.");
                    return;
                }
                show(current + 1, true);
            });
            if (perGroup) {
                perGroup.addEventListener("change", function () {
                    regroup(parseInt(perGroup.value, 10));
                });
            }
            if (position) {
                position.addEventListener("click", function (event) {
                    event.preventDefault();
                    var group = groups[current];
                    if (!group.open) {
                        setOpen(group, true);
                        updateOpenAll();
                    }
                    // A group runs to hundreds of characters, and a live region reads
                    // them out in one piece that cannot be paused or skipped. The
                    // link puts the reader at the top of the group's text instead,
                    // so the reading stays under their own commands.
                    group.body.setAttribute("tabindex", "-1");
                    group.body.focus({preventScroll: true});
                    group.section.scrollIntoView({block: "start", behavior: reducedMotion() ? "auto" : "smooth"});
                });
            }
            if (openAll) {
                openAll.addEventListener("click", function () {
                    var close = openCount() === groups.length;
                    groups.forEach(function (group) { setOpen(group, !close); });
                    updateOpenAll();
                });
            }
            wireShortcuts();
            pinOffset();
        }

        // The pinned toolbar covers the top of the window, so a group scrolled into
        // view stops below it rather than under it.
        function pinOffset() {
            if (!toolbar || !window.ResizeObserver) {
                return;
            }
            new window.ResizeObserver(function () {
                root.style.setProperty("--toolbar-height", toolbar.offsetHeight + "px");
                setPinnedHeight();
            }).observe(toolbar);
            watchPinned();
        }

        // The query matches the CSS that makes the row sticky: a window under 641px
        // wide or 600px tall never pins it.
        function roomyForPin() {
            return !window.matchMedia || window.matchMedia("(min-width: 641px) and (min-height: 600px)").matches;
        }

        // The status line's height and the gap under it: the room the toolbar
        // gives up when it pins.
        function statusRoom() {
            var status = document.getElementById("status-text");
            return status && status.offsetHeight ?
                status.offsetHeight + (parseFloat(window.getComputedStyle(toolbar).rowGap) || 0) : 0;
        }

        // --pinned-height is the band a pinned toolbar covers at the top of the
        // window: the toolbar without its status line, plus the 0.5rem paper strip
        // drawn under its rule. The page's scroll padding takes it, so a heading or bar
        // scrolled to stops below the band. Where the toolbar never pins it is 0.
        function setPinnedHeight() {
            if (!toolbar || !roomyForPin() || !root.classList.contains("pin-controls")) {
                root.style.setProperty("--pinned-height", "0px");
                return;
            }
            var height = toolbar.offsetHeight - (toolbar.classList.contains("pinned") ? 0 : statusRoom());
            var strip = (parseFloat(window.getComputedStyle(root).fontSize) || 16) * 0.5;
            root.style.setProperty("--pinned-height", Math.max(0, Math.round(height + strip)) + "px");
        }

        // While the toolbar is pinned to the top of the window, CSS takes the status
        // line off the screen. The height it gave up becomes a bottom margin, so the
        // bars below stay where they were.
        function watchPinned() {
            if (!window.IntersectionObserver) {
                return;
            }
            var roomy = window.matchMedia ? window.matchMedia("(min-width: 641px) and (min-height: 600px)") : null;
            function setPinned(pinned) {
                if (pinned === toolbar.classList.contains("pinned")) {
                    return;
                }
                if (pinned) {
                    toolbar.style.setProperty("--status-room", statusRoom() + "px");
                    toolbar.classList.add("pinned");
                } else {
                    toolbar.classList.remove("pinned");
                    toolbar.style.removeProperty("--status-room");
                }
                setPinnedHeight();
            }
            new window.IntersectionObserver(function (entries) {
                var entry = entries[entries.length - 1];
                setPinned(entry.intersectionRatio < 1 && entry.boundingClientRect.top < 1 &&
                    roomyForPin() && window.getComputedStyle(toolbar).position === "sticky");
            }, {rootMargin: "-1px 0px 0px 0px", threshold: [0, 1]}).observe(toolbar);
            // A window made smaller while the row is pinned leaves it in place at once.
            if (roomy && roomy.addEventListener) {
                roomy.addEventListener("change", function () {
                    if (!roomy.matches) {
                        setPinned(false);
                    }
                    setPinnedHeight();
                });
            }
            setPinnedHeight();
        }

        // While music plays and the toolbar is off the screen, a one-line bar
        // pinned to the foot of the window holds Stop playback. It presses
        // whichever play key is sounding, so the player keeps one stop path.
        function watchStopBar() {
            var bar = document.getElementById("stop-bar");
            var key = document.getElementById("stop-bar-key");
            if (!bar || !key || !toolbar || !window.IntersectionObserver) {
                return null;
            }
            var toolbarShown = true;
            var playing = false;
            function update() {
                var show = playing && !toolbarShown;
                if (bar.hidden === !show) {
                    return;
                }
                bar.hidden = !show;
                root.classList.toggle("stop-bar-shown", show);
            }
            key.addEventListener("click", function () {
                var sounding = document.querySelector("#play-group.sounding, #play-whole-score.sounding, #play-range.sounding");
                if (sounding) {
                    sounding.click();
                }
            });
            new window.IntersectionObserver(function (entries) {
                toolbarShown = entries[entries.length - 1].isIntersecting;
                update();
            }).observe(toolbar);
            return function (isPlaying) {
                playing = isPlaying;
                update();
            };
        }

        function openGoTo() {
            var panel = document.getElementById("go-to");
            if (!panel || !gotoInput) {
                return;
            }
            panel.open = true;
            gotoInput.focus();
            gotoInput.select();
        }

        // Alt with a letter reaches the page through screen readers in browse mode,
        // and none of these letters opens a browser menu.
        function wireShortcuts() {
            var commands = {
                next: function () { clickIfShown("next-group"); },
                previous: function () { clickIfShown("previous-group"); },
                read: function () { clickIfShown("read-aloud"); },
                play: function () { clickIfShown("play-group"); },
                stop: stopSounding,
                goto: openGoTo
            };
            document.addEventListener("keydown", function (event) {
                var playing = Boolean(player && player.sounding());
                var command = shortcutFor(event, {
                    playing: playing,
                    sounding: playing || Boolean(reading),
                    typing: typingIn(event.target)
                });
                if (!command) {
                    return;
                }
                event.preventDefault();
                commands[command]();
            });
        }

        // Reading aloud with each bar played stops both together.
        function stopSounding() {
            if (reading) {
                stopReading(true);
            } else if (player) {
                player.stop(true);
            }
        }

        function clickIfShown(id) {
            var button = document.getElementById(id);
            if (button && !button.hidden && !button.disabled) {
                button.click();
            }
        }

        function announce(text) {
            // A screen reader would speak over the voice reading the bars, so the
            // live region waits until the reading ends; the status lines still change.
            if (!live || reading) {
                return;
            }
            live.textContent = "";
            window.setTimeout(function () { live.textContent = text; }, 50);
            window.clearTimeout(clearLive);
            clearLive = window.setTimeout(function () { live.textContent = ""; }, 10000);
        }

        function wireShareLink() {
            var field = document.getElementById("share-link");
            var button = document.getElementById("copy-share-link");
            var status = document.getElementById("share-link-status");
            if (!field || !button) {
                return;
            }
            // The page only knows its own path; the address bar knows the host it was reached on.
            field.value = window.location.origin + field.getAttribute("data-path");
            field.addEventListener("focus", function () { field.select(); });

            function copied(done) {
                status.textContent = "";
                window.setTimeout(function () {
                    status.textContent = done
                        ? "Link copied."
                        : "The link could not be copied. Select it and copy it.";
                }, 50);
            }

            button.addEventListener("click", function () {
                if (navigator.clipboard && window.isSecureContext) {
                    navigator.clipboard.writeText(field.value).then(function () { copied(true); }, function () {
                        field.focus();
                        copied(false);
                    });
                    return;
                }
                field.focus();
                var done = false;
                try {
                    done = document.execCommand("copy");
                } catch (error) {
                    done = false;
                }
                copied(done);
            });
        }

        // The talking score page is cached for every reader, so whether this
        // browser may change the listing is asked for once the page loads.
        function showListing() {
            var field = document.getElementById("share-link");
            var line = document.getElementById("listing-status");
            if (!field || !line || !window.fetch) {
                return;
            }
            fetch(field.getAttribute("data-path") + "/listing.json", { credentials: "same-origin" })
                .then(function (response) { return response.ok ? response.json() : null; })
                .then(function (listing) {
                    if (listing && listing.known && listing.can_rewrite === false) {
                        offerCopy();
                    }
                    var hash = window.location.hash;
                    if (hash === "#editing-granted" || hash === "#editing-link-off") {
                        var granted = hash === "#editing-granted" && listing && listing.can_rewrite;
                        line.textContent = granted
                            ? "Editing link opened: the Wording tab in Settings now rewrites this talking score."
                            : "This editing link has been turned off. Ask for a new one to change this talking score.";
                        line.hidden = false;
                        landOn(line);
                        return;
                    }
                    if (!listing || !listing.known || listing.from_library) {
                        return;
                    }
                    var saved = hash === "#listing-saved";
                    line.textContent = listing.listed
                        ? (saved ? "Now listed in Find a score. " : "Listed in Find a score. ")
                        : (saved ? "Now private: only people with this link can open it. "
                            : "Private: only people with this link can open it. ");
                    if (listing.editors) {
                        line.textContent += listing.editors === "anyone"
                            ? "Anyone with the link can change it. " : "Only this browser can change it. ";
                    }
                    if (listing.can_change) {
                        var change = document.createElement("a");
                        change.href = listing.change_url;
                        change.textContent = "Change sharing";
                        line.appendChild(change);
                    }
                    line.hidden = false;
                    if (saved) {
                        landOn(line);
                    }
                })
                .catch(function () {});
        }

        // Back from the sharing page or an editing link: the line names what
        // changed, and a reload does not say it again.
        function landOn(line) {
            var panel = line.closest("details");
            if (panel) {
                panel.open = true;
            }
            line.setAttribute("tabindex", "-1");
            line.focus();
            if (window.history && window.history.replaceState) {
                window.history.replaceState(null, "", window.location.pathname + window.location.search);
            }
        }

        // In a browser that may not rewrite this talking score, the Wording form
        // makes a copy with a link of its own.
        function offerCopy() {
            var button = document.getElementById("rewrite-score");
            var hint = document.getElementById("rewrite-hint");
            if (button) {
                button.textContent = "Make a copy";
            }
            if (hint) {
                hint.textContent = "Gives the copy its own link and leaves this talking score unchanged";
            }
        }

        function wireSettings() {
            var settingsForm = document.getElementById("panel-text");
            if (!settingsForm) {
                return;
            }
            var sizeInputs = settingsForm.querySelectorAll('input[name="size"]');
            var stack = document.getElementById("setting-stack");
            var theme = document.getElementById("setting-theme");
            var interfaceBox = document.getElementById("setting-interface");
            var interfaceRow = document.getElementById("interface-row");
            var pin = document.getElementById("setting-pin");
            wireTabs();

            function reflect() {
                Array.prototype.forEach.call(sizeInputs, function (input) {
                    var card = input.closest(".size");
                    if (card) {
                        card.classList.toggle("checked", input.checked);
                    }
                });
                if (stack) {
                    // Extra large always stacks, so the box shows that and cannot be cleared.
                    stack.checked = stacked(prefs);
                    stack.disabled = prefs.size === "xlarge";
                    // A greyed box is the whole explanation to anyone reading the
                    // screen, so the reason is written out beside it as well.
                    var locked = document.getElementById("stack-locked");
                    if (locked) {
                        locked.hidden = !stack.disabled;
                    }
                }
                if (interfaceRow) {
                    interfaceRow.hidden = !(prefs.size === "large" || prefs.size === "xlarge");
                }
            }

            Array.prototype.forEach.call(sizeInputs, function (input) {
                input.checked = input.value === (prefs.size || "standard");
                input.addEventListener("change", function () {
                    prefs.size = input.value === "standard" ? undefined : input.value;
                    applyAppearance(prefs);
                    reflect();
                    savePrefs();
                    // Extra large turns one note per line on and locks the box, so
                    // the side effect is said rather than left to be discovered.
                    if (stack && stack.disabled) {
                        announce("Extra large text. One note per line is always on at this size.");
                    }
                });
            });
            if (stack) {
                stack.addEventListener("change", function () {
                    prefs.stack = stack.checked || undefined;
                    applyAppearance(prefs);
                    savePrefs();
                });
            }
            if (interfaceBox) {
                interfaceBox.checked = prefs.interface !== false;
                interfaceBox.addEventListener("change", function () {
                    prefs.interface = interfaceBox.checked ? undefined : false;
                    applyAppearance(prefs);
                    savePrefs();
                });
            }
            if (pin) {
                pin.checked = prefs.pin !== false;
                pin.addEventListener("change", function () {
                    prefs.pin = pin.checked ? undefined : false;
                    applyAppearance(prefs);
                    setPinnedHeight();
                    savePrefs();
                });
            }
            if (theme) {
                theme.value = effectiveTheme(prefs);
                theme.addEventListener("change", function () {
                    prefs.theme = theme.value;
                    applyAppearance(prefs);
                    savePrefs();
                });
            }
            reflect();
        }

        // The settings tabs follow the usual tab keys: the arrows move between tabs
        // and Tab moves into the open panel. Without script every panel shows.
        function wireTabs() {
            var list = document.querySelector("#settings .tabs");
            if (!list) {
                return;
            }
            list.hidden = false;
            var tabs = Array.prototype.slice.call(list.querySelectorAll('[role="tab"]'));
            function shown() {
                return tabs.filter(function (tab) { return !tab.hidden; });
            }
            function select(chosen, focus) {
                tabs.forEach(function (tab) {
                    var selected = tab === chosen;
                    tab.setAttribute("aria-selected", selected ? "true" : "false");
                    tab.tabIndex = selected ? 0 : -1;
                    var panel = document.getElementById(tab.getAttribute("aria-controls"));
                    if (panel) {
                        panel.hidden = !selected;
                    }
                });
                if (focus) {
                    chosen.focus();
                }
            }
            tabs.forEach(function (tab) {
                tab.addEventListener("click", function () { select(tab, false); });
                tab.addEventListener("keydown", function (event) {
                    var visible = shown();
                    var at = visible.indexOf(tab);
                    var next = null;
                    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
                        next = visible[(at + 1) % visible.length];
                    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
                        next = visible[(at - 1 + visible.length) % visible.length];
                    } else if (event.key === "Home") {
                        next = visible[0];
                    } else if (event.key === "End") {
                        next = visible[visible.length - 1];
                    }
                    if (next) {
                        event.preventDefault();
                        select(next, true);
                    }
                });
            });
            select(tabs[0], false);
        }

        // The page is written once and served to everyone, so its Wording form
        // asks for a form token just before it is sent.
        var wording = document.getElementById("panel-wording");
        if (wording) {
            wording.addEventListener("submit", function (event) {
                event.preventDefault();
                var error = document.getElementById("rewrite-error");
                if (!wording.querySelector('input[name="style"]:checked')) {
                    error.textContent = "Choose a style.";
                    return;
                }
                var button = document.getElementById("rewrite-score");
                button.disabled = true;
                fetch("/form-token", { credentials: "same-origin" }).then(function (response) {
                    if (!response.ok) {
                        throw new Error("no token");
                    }
                    return response.json();
                }).then(function (answer) {
                    wording.elements.csrfmiddlewaretoken.value = answer.token;
                    wording.submit();
                }, function () {
                    button.disabled = false;
                    error.textContent = "The talking score could not be rewritten. Check your connection and press " + button.textContent + " again.";
                });
            });
        }

        // Playback choices are kept alongside the reading settings, so a reader who
        // needs half speed or the click sets them once. The speed, the click and the
        // repeat and the choice of sounds mean the same in any score. The instruments
        // and the balance name positions in one score's part list, so they are kept
        // against that score.
        var SHARED_PLAYBACK = ["speed", "click", "repeat", "sampled"];
        var SCORE_PLAYBACK = ["voice", "forward"];

        function rememberPlayback(name, value) {
            if (SCORE_PLAYBACK.indexOf(name) === -1) {
                prefs.playback = prefs.playback || {};
                prefs.playback[name] = value;
            } else if (scoreKey) {
                var byScore = prefs.playbackByScore && typeof prefs.playbackByScore === "object"
                    ? prefs.playbackByScore : {};
                var kept = byScore[scoreKey] || {};
                delete byScore[scoreKey];
                var keys = Object.keys(byScore);
                while (keys.length >= REMEMBERED_SCORES) {
                    delete byScore[keys.shift()];
                }
                kept[name] = value;
                byScore[scoreKey] = kept;
                prefs.playbackByScore = byScore;
            }
            savePrefs();
        }

        function restorePlayback(playbackControls) {
            var shared = prefs.playback || {};
            var perScore = (scoreKey && prefs.playbackByScore && prefs.playbackByScore[scoreKey]) || {};
            SHARED_PLAYBACK.concat(SCORE_PLAYBACK).forEach(function (name) {
                var control = playbackControls[name];
                if (!control) {
                    return;
                }
                var saved = SCORE_PLAYBACK.indexOf(name) === -1 ? shared[name] : perScore[name];
                if (saved !== undefined) {
                    if (control.type === "checkbox") {
                        control.checked = Boolean(saved);
                    } else {
                        // A saved choice from a score with different parts, or from an
                        // earlier list of speeds, leaves the control on what the page
                        // was written with rather than on its first option.
                        var written = control.value;
                        control.value = saved;
                        if (control.selectedIndex === -1) {
                            control.value = written;
                        }
                    }
                }
                control.addEventListener("change", function () {
                    rememberPlayback(name, control.type === "checkbox" ? control.checked : control.value);
                });
            });
        }

        // The bars typed into From bar and To bar, as counted bars, or null after
        // saying what to type instead.
        function chosenRange() {
            var fromInput = document.getElementById("range-start");
            var toInput = document.getElementById("range-end");
            var error = document.getElementById("range-error");
            var from = countedForPrinted[parseInt(fromInput.value, 10)];
            var to = lastCountedForPrinted[parseInt(toInput.value, 10)];
            var message = "";
            var wrong = null;
            if (from === undefined) {
                message = "Enter a first bar from " + data.firstPrintedBar + " to " + data.lastPrintedBar + ".";
                wrong = fromInput;
            } else if (to === undefined) {
                message = "Enter a last bar from " + data.firstPrintedBar + " to " + data.lastPrintedBar + ".";
                wrong = toInput;
            } else if (to < from) {
                message = "Enter a last bar of " + fromInput.value + " or later.";
                wrong = toInput;
            }
            [fromInput, toInput].forEach(function (input) {
                if (input === wrong) {
                    input.setAttribute("aria-invalid", "true");
                } else {
                    input.removeAttribute("aria-invalid");
                }
            });
            error.textContent = message;
            if (wrong) {
                announce(message);
                return null;
            }
            return { start: from, end: to };
        }

        // The saved file follows the open group, so it holds the bars on screen.
        var midiLink = data.midi ? document.getElementById("download-midi") : null;

        // Playback of the open group. The player is a separate script when audio is available.
        var playButton = document.getElementById("play-group");
        var playAllButton = document.getElementById("play-whole-score");
        var statusLine = document.getElementById("status-text");
        var stopBar = watchStopBar();
        if (data.midi && window.TalkingScoresPlayer) {
            var playbackControls = {
                status: statusLine,
                announce: announce,
                play: playButton,
                playAll: playAllButton,
                speed: document.getElementById("speed"),
                voice: document.getElementById("setting-voice"),
                click: document.getElementById("setting-click"),
                forward: document.getElementById("setting-forward"),
                repeat: document.getElementById("setting-repeat"),
                sampled: document.getElementById("setting-sampled"),
                rangeLabel: rangeLabel,
                // The open group is marked as playing while it, or the whole score
                // around it, sounds; a chosen range may lie elsewhere, so it marks nothing.
                playback: function (what) {
                    if (what === "group" || what === "whole") {
                        document.body.setAttribute("data-playing", what);
                    } else {
                        document.body.removeAttribute("data-playing");
                    }
                    if (stopBar) {
                        stopBar(Boolean(what));
                    }
                },
                playRange: document.getElementById("play-range"),
                // Asked for only as the typed bars are about to play, by the button or
                // by Enter. A range that cannot play leaves the reading going.
                chosenRange: function () {
                    var range = chosenRange();
                    if (range && reading) {
                        stopReading(false);
                    }
                    return range;
                },
                remember: rememberPlayback
            };
            restorePlayback(playbackControls);
            player = window.TalkingScoresPlayer(data, playbackControls);
            // Enter in either bar box plays the bars typed, as it goes to the bar in
            // Bar number, even while the last range typed is still playing.
            ["range-start", "range-end"].forEach(function (id) {
                wire(id, "keydown", function (event) {
                    if (event.key === "Enter") {
                        event.preventDefault();
                        player.playChosen();
                    }
                });
            });
        } else if (playButton) {
            playButton.disabled = true;
            if (playAllButton) {
                playAllButton.disabled = true;
            }
            if (statusLine) {
                statusLine.textContent = "A downloaded page cannot play the music. Open it on the Talking Scores website to hear these bars.";
            }
        }


        // Reading aloud: the open group's words in the device's own voice, bar by
        // bar, with each bar played after its words when the reader asks for it.
        var readAloudButton = document.getElementById("read-aloud");
        var readAloudText = statusLine;
        var readingTab = document.getElementById("tab-reading");
        var speakingVoice = document.getElementById("setting-speaking-voice");
        var readingSpeed = document.getElementById("setting-reading-speed");
        var readAndPlay = document.getElementById("setting-read-and-play");
        var sayBars = document.getElementById("setting-say-bars");
        var speech = null;
        var reading = null;

        if (readAloudButton && window.TalkingScoresSpeech && window.TalkingScoresSpeech.available()) {
            speech = window.TalkingScoresSpeech.create({
                rate: function () {
                    var chosen = readingSpeed ? parseInt(readingSpeed.value, 10) : 100;
                    return (chosen > 0 ? chosen : 100) / 100;
                },
                voice: function () {
                    return speakingVoice ? speakingVoice.value : "";
                },
                failed: function (message) {
                    readingState(message);
                    announce(message);
                }
            });
            [readAloudButton, readingTab].forEach(function (element) {
                if (element) {
                    element.hidden = false;
                }
            });
            restoreReading();
            readAloudButton.addEventListener("click", function () {
                if (reading) {
                    stopReading(true);
                } else {
                    readAloud();
                }
            });
            // Playback and reading aloud share the one speaker, so starting either
            // ends the other.
            // The player has already acted on these presses, so the reading stops
            // without stopping the playback the reader has just asked for.
            [playButton, playAllButton].forEach(function (button) {
                if (button) {
                    button.addEventListener("click", function () {
                        if (reading) {
                            stopReading(false, true);
                        }
                    });
                }
            });
            wireVoices();
            if (player && playbackControls) {
                playbackControls.sayBars = sayBars;
                playbackControls.sayBar = function (number) {
                    // Each bar read aloud already starts with its number.
                    if (!reading) {
                        speech.say(number === data.pickupBar ? "Pickup" : printedNumber(number));
                    }
                };
            }
        }

        // The voices a device offers arrive after the page loads, and the natural
        // voices only once they have been downloaded, so the list is rebuilt as
        // either changes and keeps the reader's choice when it is still offered.
        function wireVoices() {
            var naturalBox = document.getElementById("natural-voices");
            var naturalText = document.getElementById("natural-voices-text");
            var download = document.getElementById("download-voices");
            var tryVoice = document.getElementById("try-voice");
            var natural = window.TalkingScoresSpeech.natural;

            function fill() {
                if (!speakingVoice) {
                    return;
                }
                var wanted = speakingVoice.value || (prefs.readAloud && prefs.readAloud.voice) || "";
                speakingVoice.textContent = "";
                var usual = document.createElement("option");
                usual.value = "";
                usual.textContent = "The device’s usual voice";
                speakingVoice.appendChild(usual);
                [["Natural voices", natural && natural.ready() ? natural.voices() : []],
                 ["On this device", window.TalkingScoresSpeech.deviceVoices()]].forEach(function (pair) {
                    if (!pair[1].length) {
                        return;
                    }
                    var group = document.createElement("optgroup");
                    group.label = pair[0];
                    pair[1].forEach(function (voice) {
                        var option = document.createElement("option");
                        option.value = voice.id;
                        option.textContent = voice.label;
                        group.appendChild(option);
                    });
                    speakingVoice.appendChild(group);
                });
                speakingVoice.value = wanted;
                if (speakingVoice.selectedIndex === -1) {
                    speakingVoice.value = "";
                }
            }

            function reflectNatural() {
                if (!naturalBox || !natural || !natural.supported()) {
                    return;
                }
                naturalBox.hidden = natural.ready();
            }

            fill();
            reflectNatural();
            window.TalkingScoresSpeech.onVoicesChanged(fill);
            if (natural && natural.stored()) {
                // Kept from an earlier visit, so it loads from this browser's own storage.
                natural.load().then(function () { fill(); reflectNatural(); }, function () {});
            }
            if (download && natural) {
                download.addEventListener("click", function () {
                    download.disabled = true;
                    naturalText.textContent = "Downloading natural voices";
                    announce("Downloading natural voices. This can take a few minutes.");
                    natural.load(function (percent) {
                        naturalText.textContent = "Downloading natural voices, " + percent + "%";
                    }).then(function () {
                        fill();
                        reflectNatural();
                        var first = natural.voices()[0];
                        if (first && speakingVoice) {
                            speakingVoice.value = first.id;
                            rememberVoice();
                            speakingVoice.focus();
                        }
                        announce("Natural voices ready. " + (first ? "Speaking voice set to " + first.label + "." : ""));
                    }, function () {
                        download.disabled = false;
                        naturalText.textContent = "Natural voices did not download. Check your connection and try again.";
                        announce(naturalText.textContent);
                    });
                });
            }
            function rememberVoice() {
                prefs.readAloud = prefs.readAloud && typeof prefs.readAloud === "object" ? prefs.readAloud : {};
                prefs.readAloud.voice = speakingVoice.value;
                savePrefs();
            }
            if (speakingVoice) {
                speakingVoice.addEventListener("change", rememberVoice);
            }
            if (tryVoice) {
                tryVoice.addEventListener("click", function () {
                    if (reading) {
                        stopReading(false);
                    }
                    speech.say("Bar 1. Beat 1, crotchet high C sharp. Beat 2, quaver mid A.");
                });
            }
        }

        // The reading settings mean the same in any score, so they are kept once.
        function restoreReading() {
            var saved = prefs.readAloud && typeof prefs.readAloud === "object" ? prefs.readAloud : {};
            [["speed", readingSpeed], ["andPlay", readAndPlay], ["sayBars", sayBars]].forEach(function (pair) {
                var name = pair[0];
                var control = pair[1];
                if (!control) {
                    return;
                }
                if (saved[name] !== undefined) {
                    if (control.type === "checkbox") {
                        control.checked = Boolean(saved[name]);
                    } else {
                        var written = control.value;
                        control.value = saved[name];
                        if (control.selectedIndex === -1) {
                            control.value = written;
                        }
                    }
                }
                control.addEventListener("change", function () {
                    prefs.readAloud = prefs.readAloud && typeof prefs.readAloud === "object" ? prefs.readAloud : {};
                    prefs.readAloud[name] = control.type === "checkbox" ? control.checked : control.value;
                    savePrefs();
                });
            });
        }

        function readingState(text) {
            if (readAloudText) {
                readAloudText.textContent = text;
            }
        }

        function readingButton(active) {
            var label = readAloudButton.querySelector(".label") || readAloudButton;
            label.textContent = active ? "Stop reading" : "Read aloud";
        }

        // The words of one bar as the page writes them, every note included: a
        // closed "Show the notes" still holds the beats, and its summary is only
        // the control that opens them.
        function spokenBar(bar) {
            var lines = [];
            Array.prototype.forEach.call(bar.querySelectorAll("h3, p, li"), function (element) {
                if (element.closest("summary") || element.closest("[aria-hidden='true']")) {
                    return;
                }
                // Every finger is read only once the reader opens it for that bar.
                var everyFinger = element.closest("details.every-finger");
                if (everyFinger && !everyFinger.open) {
                    return;
                }
                var text;
                var beat = element.tagName === "LI" ? element.querySelector("b") : null;
                if (beat) {
                    var notes = element.querySelector(".notes");
                    text = beat.textContent + ", " + (notes ? notes.textContent : "");
                } else {
                    text = element.textContent;
                }
                text = text.replace(/\s+/g, " ").trim();
                if (text) {
                    lines.push(/[.,;:?]$/.test(text) ? text : text + ".");
                }
            });
            return lines.join(" ");
        }

        function barName(number) {
            return number === data.pickupBar ? "the pickup bar" : "bar " + printedNumber(number);
        }

        function readAloud() {
            if (player) {
                player.stop();
            }
            var group = groups[current];
            var withPlayback = Boolean(player && readAndPlay && readAndPlay.checked);
            var run = { group: group, bar: null };
            var index = 0;
            reading = run;
            readingButton(true);

            function next() {
                if (reading !== run) {
                    return;
                }
                if (index >= group.members.length) {
                    finishReading(run);
                    return;
                }
                var bar = group.members[index++];
                var number = barNumber(bar);
                run.bar = number;
                readingState("Reading " + barName(number) + ".");
                speech.say(spokenBar(bar), function (heard) {
                    if (reading !== run) {
                        return;
                    }
                    if (!heard) {
                        // The voice failed rather than being stopped, so the button
                        // goes back to Read aloud instead of staying on Stop reading.
                        reading = null;
                        readingButton(false);
                        var failed = "Could not read " + barName(number) + " aloud. Choose another speaking voice in Settings.";
                        readingState(failed);
                        announce(failed);
                        return;
                    }
                    if (!withPlayback) {
                        next();
                        return;
                    }
                    readingState("Playing " + barName(number) + ".");
                    player.playOnce({ start: number, end: number }).then(function (finished) {
                        if (reading !== run) {
                            return;
                        }
                        if (finished) {
                            next();
                        } else {
                            // The player has said why the bar did not play.
                            reading = null;
                            readingButton(false);
                            readingState("Stopped at " + barName(number) + ".");
                        }
                    });
                });
            }
            next();
        }

        function stopReading(spoken, playerDone) {
            var run = reading;
            reading = null;
            speech.cancel();
            readingButton(false);
            if (!playerDone && run && run.bar !== null && player && readAndPlay && readAndPlay.checked) {
                player.stop();
            }
            var said = run && run.bar !== null
                ? "Stopped reading at " + barName(run.bar) + "."
                : "Nothing is being read.";
            readingState(said);
            if (spoken) {
                announce(said);
            }
        }

        // The end of a group names where the reading goes next, and puts the reader
        // on the control that takes them there.
        function finishReading(run) {
            reading = null;
            readingButton(false);
            var index = groups.indexOf(run.group);
            var done = "Finished reading " + rangeLabel(run.group.start, run.group.end, false) + ".";
            var said;
            if (index >= 0 && index < groups.length - 1) {
                var following = groups[index + 1];
                said = done + " Next group is " + rangeLabel(following.start, following.end, false) + ".";
                var nextButton = document.getElementById("next-group");
                if (nextButton) {
                    nextButton.focus();
                }
            } else {
                said = done + " This is the last group.";
            }
            readingState(said);
            announce(said);
        }
        buildGroups(barsPerGroup);
        if (document.fonts && document.fonts.ready) {
            document.fonts.ready.then(sizePosition);
        }

        // A #bar- address puts focus on that bar; a #group- address on the group.
        function placeFromHash() {
            var match = /^#(group|bar)-(\d+)$/.exec(window.location.hash);
            return match ? { number: parseInt(match[2], 10), bar: match[1] === "bar" } : null;
        }

        var hashPlace = placeFromHash();
        var startBar = data.firstBar;
        if (hashPlace !== null) {
            startBar = hashPlace.number;
        } else if (scoreKey && prefs.positions && typeof prefs.positions[scoreKey] === "number") {
            startBar = prefs.positions[scoreKey];
        }
        var startIndex = groupIndexForBar(startBar);
        show(startIndex < 0 ? 0 : startIndex, false);
        if (hashPlace !== null) {
            // The browser's own jump to the fragment lands after this and clears focus, so wait for it.
            var focusGroup = function () {
                show(current, true, false, hashPlace.bar ? hashPlace.number : undefined);
            };
            if (document.readyState === "complete") {
                window.setTimeout(focusGroup, 0);
            } else {
                window.addEventListener("load", function () { window.setTimeout(focusGroup, 0); });
            }
        }

        window.addEventListener("hashchange", function () {
            var place = placeFromHash();
            if (place === null) {
                return;
            }
            var index = groupIndexForBar(place.number);
            if (index >= 0 && (index !== current || place.bar)) {
                show(index, true, false, place.bar ? place.number : undefined);
            }
        });
    });
})();
