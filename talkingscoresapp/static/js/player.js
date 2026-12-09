/* Playback of the open group, from a MIDI file of that range played in the browser.

   The server sends one file per range of bars holding every part at its written
   speed. Choosing parts, the speed, the metronome click, the balance and
   repeating all happen here, so a range needs only that one file however it is
   played. */
(function () {
    "use strict";

    var DEFAULT_TEMPO = 500000;
    var LOOKAHEAD_SECONDS = 1.2;
    var SCHEDULER_MS = 200;
    var GAP_BEFORE_REPEAT = 0.6;
    var REMEMBERED_RANGES = 4;
    var LATE_TOLERANCE = 0.02;
    // A range that loads within this time starts with one announcement rather
    // than a loading message followed at once by a playing one.
    var LOADING_ANNOUNCE_MS = 700;
    // A browser that holds the audio clock without a press never settles its
    // resume, so playback stops waiting after this long and says what to press.
    var RESUME_WAIT_MS = 2500;
    // A sound bank still arriving after this long is left to finish in the
    // background while the run plays in simple tones.
    var SOUNDS_WAIT_MS = 12000;
    // A request for a range that has not answered by now is reported as lost.
    var RANGE_WAIT_MS = 30000;

    /* Reading a standard MIDI file. */

    function unreadable(reason) {
        var error = new Error(reason);
        error.arrived = true;
        return error;
    }

    function Reader(bytes) {
        this.bytes = bytes;
        this.at = 0;
    }

    Reader.prototype.byte = function () {
        return this.bytes[this.at++];
    };

    Reader.prototype.word = function (length) {
        var value = 0;
        for (var i = 0; i < length; i++) {
            value = value * 256 + (this.bytes[this.at++] || 0);
        }
        return value;
    };

    Reader.prototype.variable = function () {
        var value = 0;
        var byte;
        // Four bytes is the most the format allows, and stopping there keeps a
        // corrupt file from producing a negative delta.
        for (var read = 0; read < 4; read++) {
            byte = this.bytes[this.at++];
            if (byte === undefined) {
                throw unreadable("the file ends inside an event");
            }
            value = value * 128 + (byte & 0x7f);
            if (!(byte & 0x80)) {
                return value;
            }
        }
        throw unreadable("a delta time is too long");
    };

    Reader.prototype.text = function (length) {
        var out = "";
        for (var i = 0; i < length; i++) {
            out += String.fromCharCode(this.bytes[this.at++]);
        }
        return out;
    };

    function readTrack(reader, end) {
        var events = [];
        var ticks = 0;
        var running = 0;
        while (reader.at < end) {
            ticks += reader.variable();
            var status = reader.bytes[reader.at];
            if (status & 0x80) {
                reader.at++;
                // Meta and system common events cancel running status; the real-time
                // bytes above them may fall between two events without disturbing it.
                if (status < 0xf0 || status === 0xff) {
                    running = status < 0xf0 ? status : 0;
                } else if (status <= 0xf7) {
                    running = 0;
                }
            } else {
                if (!running) {
                    throw unreadable("an event has no status byte");
                }
                status = running;
            }
            if (status === 0xff) {
                var type = reader.byte();
                var length = reader.variable();
                var after = reader.at + length;
                if (type === 0x51 && length >= 3) {
                    events.push({ ticks: ticks, kind: "tempo", value: reader.word(3) });
                } else if (type === 0x06) {
                    var bar = /^bar (\d+)$/.exec(reader.text(Math.min(length, after - reader.at)));
                    if (bar) {
                        events.push({ ticks: ticks, kind: "bar", number: parseInt(bar[1], 10) });
                    }
                } else if (type === 0x58 && length >= 2) {
                    events.push({
                        ticks: ticks,
                        kind: "time",
                        beats: reader.byte(),
                        unit: Math.pow(2, reader.byte())
                    });
                }
                reader.at = after;
                if (type === 0x2f) {
                    break;
                }
            } else if (status === 0xf0 || status === 0xf7) {
                reader.at += reader.variable();
            } else if (status > 0xf0) {
                // System messages carry no music. Their length is fixed by the status
                // byte, and reading the wrong number of bytes would lose the track.
                reader.at += status === 0xf2 ? 2 : (status === 0xf1 || status === 0xf3 ? 1 : 0);
            } else {
                var command = status & 0xf0;
                var channel = status & 0x0f;
                if (command === 0x90 || command === 0x80) {
                    var note = reader.byte();
                    var velocity = reader.byte();
                    events.push({
                        ticks: ticks,
                        kind: command === 0x90 && velocity > 0 ? "on" : "off",
                        note: note,
                        velocity: velocity,
                        channel: channel
                    });
                } else if (command === 0xc0) {
                    events.push({ ticks: ticks, kind: "program", channel: channel, program: reader.byte() });
                } else if (command === 0xd0) {
                    reader.at++;
                } else {
                    reader.at += 2;
                }
            }
        }
        reader.at = end;
        return events;
    }

    function parseMidi(buffer) {
        var reader = new Reader(new Uint8Array(buffer));
        if (reader.bytes.length < 14 || reader.text(4) !== "MThd") {
            throw unreadable("the file does not start with a MIDI header");
        }
        var headerLength = reader.word(4);
        var headerEnd = reader.at + headerLength;
        var format = reader.word(2);
        var trackCount = reader.word(2);
        var division = reader.word(2);
        if (format === 2) {
            // Format 2 tracks are separate pieces, not parts sounding together.
            throw unreadable("the file holds independent sequences");
        }
        if (division & 0x8000 || division === 0) {
            // Frame timing carries no relation to the metronome marks this player follows.
            throw unreadable("the file is timed in frames");
        }
        reader.at = headerEnd;
        var tracks = [];
        for (var i = 0; i < trackCount && reader.at + 8 <= reader.bytes.length; i++) {
            if (reader.text(4) !== "MTrk") {
                break;
            }
            var length = reader.word(4);
            tracks.push(readTrack(reader, Math.min(reader.at + length, reader.bytes.length)));
        }
        if (!tracks.length) {
            throw unreadable("the file holds no tracks");
        }
        return { division: division, tracks: tracks };
    }

    /* Turning ticks into seconds, following the metronome marks in the file. */

    function tempoMap(midi) {
        var changes = [];
        midi.tracks.forEach(function (track) {
            track.forEach(function (event) {
                if (event.kind === "tempo") {
                    changes.push({ ticks: event.ticks, value: event.value });
                }
            });
        });
        changes.sort(function (a, b) { return a.ticks - b.ticks; });
        var points = [{ ticks: 0, seconds: 0, value: DEFAULT_TEMPO }];
        changes.forEach(function (change) {
            var last = points[points.length - 1];
            if (change.ticks <= last.ticks) {
                last.value = change.value;
                return;
            }
            points.push({
                ticks: change.ticks,
                seconds: last.seconds + (change.ticks - last.ticks) * last.value / 1000000 / midi.division,
                value: change.value
            });
        });
        return function (ticks) {
            var point = points[0];
            for (var i = 1; i < points.length && points[i].ticks <= ticks; i++) {
                point = points[i];
            }
            return point.seconds + (ticks - point.ticks) * point.value / 1000000 / midi.division;
        };
    }

    /* The beat the metronome counts, which follows every change of time signature.
       A compound meter is counted in dotted beats, the way players count it. */
    function beatGrid(midi, lastTick) {
        var changes = [];
        midi.tracks.forEach(function (track) {
            track.forEach(function (event) {
                if (event.kind === "time" && event.beats > 0 && event.unit > 0) {
                    changes.push(event);
                }
            });
        });
        changes.sort(function (a, b) { return a.ticks - b.ticks; });
        if (!changes.length || changes[0].ticks > 0) {
            changes.unshift({ ticks: 0, beats: 4, unit: 4 });
        }
        var beats = [];
        changes.forEach(function (change, index) {
            var compound = change.unit >= 8 && change.beats % 3 === 0 && change.beats > 3;
            var step = midi.division * 4 / change.unit * (compound ? 3 : 1);
            var perBar = compound ? change.beats / 3 : change.beats;
            var until = index + 1 < changes.length ? changes[index + 1].ticks : lastTick;
            var counted = 0;
            for (var ticks = change.ticks; ticks < until; ticks += step) {
                beats.push({ ticks: ticks, strong: counted % perBar === 0 });
                counted++;
            }
        });
        return beats;
    }

    /* One instrument sounds a pitch once at a time: a second start on a pitch
       already sounding cuts the first short there and holds on to whichever ends
       later. Sounded as written, the first note to stop silences both, and two
       starts in the same instant sound as one louder note. */
    var RESTRIKE_GAP = 0.004;

    function oneAtATime(notes) {
        var last = {};
        var kept = [];
        notes.forEach(function (next) {
            var key = (next.percussion ? "p" : "") + next.note;
            var before = last[key];
            if (before && next.start < before.end) {
                if (next.start - before.start < RESTRIKE_GAP) {
                    before.end = Math.max(before.end, next.end);
                    before.velocity = Math.max(before.velocity, next.velocity);
                    return;
                }
                next.end = Math.max(next.end, before.end);
                before.end = next.start - RESTRIKE_GAP;
            } else if (before && next.start - before.end < RESTRIKE_GAP) {
                // A note restruck the instant the last one stops is let go just
                // before, so the stop cannot land after the new start.
                before.end = Math.max(before.start, next.start - RESTRIKE_GAP);
            }
            last[key] = next;
            kept.push(next);
        });
        return kept;
    }

    /* The notes of every part, in the order the reading page names them, with the
       click track alongside. */

    function collect(midi, expectedParts) {
        var seconds = tempoMap(midi);
        // The written file stops at the last note, and the end-of-track mark that
        // follows it sits a beat further on, so neither says where the range ends.
        // The closing speed the server writes on the final barline does.
        var lastTick = 0;
        midi.tracks.forEach(function (track) {
            track.forEach(function (event) {
                lastTick = Math.max(lastTick, event.ticks);
            });
        });

        function held(started, endTicks) {
            return {
                start: seconds(started.ticks),
                end: seconds(Math.max(endTicks, started.ticks)),
                note: started.note,
                velocity: started.velocity,
                percussion: started.channel === 9
            };
        }

        // The channel each track sounds on and the instrument it was written for,
        // so a sampled instrument can be chosen for it. A track with no notes
        // has no channel.
        var channels = [];
        var tracks = midi.tracks.map(function (track) {
            var notes = [];
            var sounding = {};
            var programs = {};
            var channel = { number: -1, program: 0 };
            // A note can be written as stopping in the same instant it starts, with
            // the stop first. Its stop is kept so the start that follows ends there
            // rather than sounding to the end of the range.
            var stoppedEarly = {};
            track.forEach(function (event) {
                if (event.kind === "program") {
                    programs[event.channel] = event.program;
                    return;
                }
                if (event.kind === "on" && channel.number === -1) {
                    channel = { number: event.channel, program: programs[event.channel] || 0 };
                }
                var key = event.channel + ":" + event.note;
                if (event.kind === "on") {
                    if (stoppedEarly[key] === event.ticks) {
                        delete stoppedEarly[key];
                        notes.push(held(event, event.ticks));
                        return;
                    }
                    // Two voices in one part can hold the same pitch at once.
                    (sounding[key] = sounding[key] || []).push(event);
                } else if (event.kind === "off") {
                    if (sounding[key] && sounding[key].length) {
                        notes.push(held(sounding[key].shift(), event.ticks));
                    } else {
                        stoppedEarly[key] = event.ticks;
                    }
                }
            });
            // A note left sounding at the end of the file is held to the end of the
            // range rather than dropped, so a tie out of the last bar is still heard.
            Object.keys(sounding).forEach(function (key) {
                sounding[key].forEach(function (started) {
                    notes.push(held(started, lastTick));
                });
            });
            notes.sort(function (a, b) { return a.start - b.start; });
            channels.push(channel);
            return oneAtATime(notes);
        });

        // The markers naming each bar sit on a track of their own, which belongs to no part.
        var bars = [];
        tracks = tracks.filter(function (notes, index) {
            var marks = midi.tracks[index].filter(function (event) { return event.kind === "bar"; });
            marks.forEach(function (event) {
                bars.push({ number: event.number, at: seconds(event.ticks) });
            });
            var markersOnly = marks.length > 0 && !notes.length;
            if (markersOnly) {
                channels[index] = null;
            }
            return !markersOnly;
        });
        channels = channels.filter(function (channel) { return channel !== null; });
        bars.sort(function (a, b) { return a.at - b.at; });

        // The file carries a conductor track holding the speed and the time signature
        // before the parts, so a leading track with no notes belongs to no part. Every
        // other track keeps its place, even when the part rests through the range.
        while (tracks.length > expectedParts && tracks.length && !tracks[0].length) {
            tracks.shift();
            channels.shift();
        }
        while (tracks.length < expectedParts) {
            tracks.push([]);
            channels.push({ number: -1, program: 0 });
        }

        var clicks = beatGrid(midi, lastTick).map(function (beat) {
            return { start: seconds(beat.ticks), strong: beat.strong };
        });
        return {
            parts: tracks,
            channels: channels,
            clicks: clicks,
            // Each bar as it is reached, in seconds into the file. A bar played again
            // after a repeat is listed again.
            bars: bars,
            duration: seconds(lastTick),
            // Seconds into the file for a point given in crotchets from its start,
            // which is how the page gives the start of each bar.
            at: function (quarters) { return seconds(quarters * midi.division); },
            // A file with a track for every part is the only one the parts can be
            // named from, so a reader is told when it does not line up.
            matches: tracks.length === expectedParts
        };
    }

    /* Sounding the notes. */

    function makeNote(context, destination, note, start, end) {
        var frequency = 440 * Math.pow(2, (note.note - 69) / 12);
        var gain = context.createGain();
        var level = Math.min(0.28, 0.06 + note.velocity / 127 * 0.22);
        var attack = 0.012;
        var release = Math.min(0.18, Math.max(0.05, (end - start) * 0.4));
        var stopAt = end + release;
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.exponentialRampToValueAtTime(level, start + attack);
        gain.gain.setTargetAtTime(level * 0.6, start + attack, 0.35);
        gain.gain.setTargetAtTime(0.0001, Math.max(start + attack, end - release), release / 3);
        // The decay never reaches zero on its own, so the tail is taken to silence
        // before the oscillator stops rather than being cut off with a click.
        gain.gain.linearRampToValueAtTime(0, stopAt);
        gain.connect(destination);

        [["triangle", 1], ["sine", 0.45]].forEach(function (shape) {
            var oscillator = context.createOscillator();
            oscillator.type = shape[0];
            oscillator.frequency.setValueAtTime(frequency, start);
            var mix = context.createGain();
            mix.gain.value = shape[1];
            oscillator.connect(mix);
            mix.connect(gain);
            oscillator.start(start);
            oscillator.stop(stopAt + 0.02);
        });
    }

    /* Percussion has no pitch to sound, so it is struck as a short tap that keeps
       the written rhythm audible. A higher note number taps higher. */
    function makeTap(context, destination, note, start) {
        var oscillator = context.createOscillator();
        var gain = context.createGain();
        oscillator.type = "square";
        oscillator.frequency.setValueAtTime(120 + (note.note % 24) * 22, start);
        gain.gain.setValueAtTime(0.0001, start);
        gain.gain.exponentialRampToValueAtTime(Math.min(0.2, 0.05 + note.velocity / 127 * 0.15), start + 0.003);
        gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.07);
        gain.gain.linearRampToValueAtTime(0, start + 0.09);
        oscillator.connect(gain);
        gain.connect(destination);
        oscillator.start(start);
        oscillator.stop(start + 0.1);
    }

    function makeClick(context, destination, at, strong) {
        var oscillator = context.createOscillator();
        var gain = context.createGain();
        oscillator.type = "square";
        oscillator.frequency.setValueAtTime(strong ? 1600 : 1100, at);
        gain.gain.setValueAtTime(0.0001, at);
        gain.gain.exponentialRampToValueAtTime(strong ? 0.16 : 0.09, at + 0.002);
        gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.045);
        gain.gain.linearRampToValueAtTime(0, at + 0.06);
        oscillator.connect(gain);
        gain.connect(destination);
        oscillator.start(at);
        oscillator.stop(at + 0.07);
    }

    var PERCUSSION_CHANNEL = 9;

    /* A synthesizer channel for each part. Percussion stays on the percussion
       channel; every other part takes a channel of its own while there are any
       left, and after that shares with an earlier part playing the same
       instrument, or else with the last part given one. */
    function assignChannels(channels) {
        var free = [];
        for (var number = 0; number < 16; number++) {
            if (number !== PERCUSSION_CHANNEL) {
                free.push(number);
            }
        }
        var given = [];
        return channels.map(function (channel) {
            if (channel.number === -1) {
                return -1;
            }
            if (channel.number === PERCUSSION_CHANNEL) {
                return PERCUSSION_CHANNEL;
            }
            if (free.length) {
                var number = free.shift();
                given.push({ number: number, program: channel.program });
                return number;
            }
            var same = given.filter(function (taken) { return taken.program === channel.program; })[0];
            return (same || given[given.length - 1]).number;
        });
    }

    window.TalkingScoresPlayer = function (data, controls) {
        var group = null;
        // The bars being played or loaded: the open group, or every bar at once.
        var target = null;
        var whole = { start: data.firstBar, end: data.lastBar, whole: true };
        var context = null;
        var master = null;
        // The sampled instruments feed this, and it is never replaced, so a stop
        // that swaps the master cannot leave them on a node that reaches nothing.
        var synthOut = null;
        // Every note of a full chord at once adds up past what the speakers can
        // take, so the sum goes through a limiter rather than clipping.
        var limiter = null;
        // The synthesizer channel each part plays on, its own wherever there are
        // enough, so each part's level and notes stay apart from the others.
        var partChannels = [];
        var partGains = [];
        // The sampled instruments, once their sound bank has loaded. Until then,
        // and whenever they cannot load, the notes sound as simple tones.
        var synth = null;
        var synthLoading = null;
        var synthFailed = false;
        var toldFailed = false;
        var sampled = false;
        var staleUntil = 0;
        var scores = {};
        var order = [];
        var timer = null;
        var playing = false;
        var pending = false;
        var music = null;
        var origin = 0;
        var cursor = { part: [], click: 0, bar: 0 };
        var stopAt = 0;
        // A run asked for by the read-aloud: it ignores Repeat playback, and the
        // caller hears whether it reached its end or was stopped.
        var once = false;
        var whenDone = null;
        // Where each bar of the run starts, in seconds into its file, for saying
        // the bar numbers as they arrive.
        var barTimes = [];
        var spokenTimers = [];
        var unmuteTimer = 0;
        var loadingTimer = 0;
        // Counts every play and stop, so an answer that arrives for a run already
        // replaced or stopped is dropped rather than starting or reporting it.
        var run = 0;

        function label(item) {
            if (!item) {
                return "this group";
            }
            if (item.whole) {
                return "the whole score";
            }
            return controls.rangeLabel(item.start, item.end, false);
        }

        function capital(text) {
            return text.charAt(0).toUpperCase() + text.slice(1);
        }

        function status(text) {
            if (controls.status) {
                controls.status.textContent = text;
            }
        }

        // The button that plays a range, named as the reader hears it.
        function buttonFor(item) {
            if (item && item.whole) {
                return "Play the whole score";
            }
            if (item && item.chosen) {
                return "Play these bars";
            }
            return "Play this group";
        }

        function show(text) {
            reflectButtons();
            status(text);
        }

        // The reading page has one place where messages are spoken, so playback
        // reports through it rather than announcing from the toolbar as well.
        function report(text) {
            window.clearTimeout(loadingTimer);
            show(text);
            if (controls.announce) {
                controls.announce(text);
            }
        }

        function waiting() {
            status(capital(label(group)) + " ready to play.");
        }

        function speedFactor() {
            var chosen = controls.speed ? parseInt(controls.speed.value, 10) : 100;
            return 100 / (chosen > 0 ? chosen : 100);
        }

        function chosenVoice() {
            if (!controls.voice) {
                return data.midi.voices[0];
            }
            return data.midi.voices[parseInt(controls.voice.value, 10)] || data.midi.voices[0];
        }

        function forwardPart() {
            if (!controls.forward || controls.forward.value === "") {
                return -1;
            }
            return parseInt(controls.forward.value, 10);
        }

        // Only a part being played can be brought forward, so the rest are closed off.
        // Says whether it had to let the chosen part go, which the reader is told.
        function reflectBalance() {
            if (!controls.forward) {
                return false;
            }
            var voice = chosenVoice();
            Array.prototype.forEach.call(controls.forward.options, function (option) {
                if (option.value !== "") {
                    option.disabled = voice.parts.indexOf(parseInt(option.value, 10)) === -1;
                }
            });
            if (controls.forward.selectedOptions[0] && controls.forward.selectedOptions[0].disabled) {
                // Clearing the control in script raises no change event, so the choice
                // is written down here rather than reappearing on the next visit.
                controls.forward.value = "";
                if (controls.remember) {
                    controls.remember("forward", "");
                }
                return true;
            }
            return false;
        }

        function audio() {
            if (!context) {
                var Context = window.AudioContext || window.webkitAudioContext;
                if (!Context) {
                    return null;
                }
                context = new Context();
                limiter = context.createDynamicsCompressor();
                limiter.threshold.value = -10;
                limiter.knee.value = 6;
                limiter.ratio.value = 12;
                limiter.attack.value = 0.003;
                limiter.release.value = 0.25;
                limiter.connect(context.destination);
                master = context.createGain();
                master.gain.value = 0.9;
                master.connect(limiter);
                synthOut = context.createGain();
                synthOut.gain.value = 0.9;
                synthOut.connect(limiter);
                // A phone call, another app taking the audio or a locked screen
                // halts the clock, and a run waiting on it would never end.
                context.onstatechange = function () {
                    if (playing && context.state !== "running") {
                        halted();
                    }
                };
            }
            return context;
        }

        // Settles as the promise does, or with the fallback once the wait is over.
        // The timer goes with whichever comes first, so none outlives its run.
        function within(promise, ms, fallback) {
            return new Promise(function (resolve, reject) {
                var timer = window.setTimeout(function () { fallback(resolve, reject); }, ms);
                promise.then(function (value) {
                    window.clearTimeout(timer);
                    resolve(value);
                }, function (error) {
                    window.clearTimeout(timer);
                    reject(error);
                });
            });
        }

        // Resolves once the clock runs, or after a wait if the browser holds it.
        function resumed() {
            var asked;
            try {
                asked = Promise.resolve(context.resume()).catch(function () {});
            } catch (error) {
                asked = Promise.resolve();
            }
            return within(asked, RESUME_WAIT_MS, function (resolve) { resolve(); });
        }

        function silence(cut) {
            if (timer) {
                window.clearInterval(timer);
                timer = null;
            }
            spokenTimers.forEach(function (id) { window.clearTimeout(id); });
            spokenTimers = [];
            // An unmute still waiting would let the notes this stop drops sound.
            window.clearTimeout(unmuteTimer);
            unmuteTimer = 0;
            if (master && context) {
                master.disconnect();
                master = context.createGain();
                master.gain.value = 0.9;
                master.connect(limiter);
            }
            partGains = [];
            // Notes already handed to the sampled instruments for the next second
            // or so would still sound after a stop. A muted channel drops them, and
            // stays muted until the last of them has come and gone.
            if (cut && synth && sampled) {
                synth.stopAll(true);
                muteSampled(true);
                staleUntil = context.currentTime + LOOKAHEAD_SECONDS;
            }
        }

        function muteSampled(muted) {
            synth.midiChannels.forEach(function (channel) {
                channel.setSystemParameter("isMuted", muted);
            });
        }

        function sampledWanted() {
            return Boolean(data.midi.sounds && window.SpessaSynth && context && context.audioWorklet
                && (!controls.sampled || controls.sampled.checked));
        }

        // Loads the sampled instruments once. Never rejects: a failure leaves the
        // simple tones in place, and is reported the first time they stand in.
        function loadSampled() {
            if (synth || synthFailed || !sampledWanted()) {
                return Promise.resolve(synth);
            }
            if (!synthLoading) {
                var sounds = data.midi.sounds;
                synthLoading = Promise.all([
                    context.audioWorklet.addModule(sounds.processor),
                    fetch(sounds.bank).then(function (response) {
                        if (!response.ok) {
                            throw new Error("the sound bank was refused");
                        }
                        return response.arrayBuffer();
                    })
                ]).then(function (results) {
                    var made = new window.SpessaSynth.WorkletSynthesizer(context);
                    made.connect(synthOut);
                    // Enough voices for a full score at once, well under the library's
                    // default, which is sized for dense MIDI files.
                    made.setSystemParameter("voiceCap", 128);
                    return made.soundBankManager.addSoundBank(results[1], "main").then(function () {
                        return made.isReady;
                    }).then(function () {
                        synth = made;
                        return synth;
                    });
                }).catch(function () {
                    synthFailed = true;
                    synthLoading = null;
                    return null;
                });
            }
            return synthLoading;
        }

        function openGains() {
            sampled = Boolean(synth) && sampledWanted();
            var voice = chosenVoice();
            var forward = forwardPart();
            partGains = music.parts.map(function (notes, index) {
                var gain = context.createGain();
                if (voice.parts.indexOf(index) === -1) {
                    gain.gain.value = 0;
                } else if (forward === -1) {
                    gain.gain.value = 1;
                } else {
                    gain.gain.value = index === forward ? 1 : 0.32;
                }
                gain.connect(master);
                return gain;
            });
            if (!sampled) {
                return;
            }
            // Each part plays on its own channel with the instrument it was written
            // for, at the level its balance setting gives it. The file can put
            // several parts on one channel, where one part's level would set them all.
            partChannels = assignChannels(music.channels);
            music.channels.forEach(function (channel, index) {
                var number = partChannels[index];
                if (number === -1) {
                    return;
                }
                if (number !== PERCUSSION_CHANNEL) {
                    synth.programChange(number, channel.program);
                }
                synth.midiChannels[number].setSystemParameter("gain", partGains[index].gain.value);
            });
            var wait = staleUntil - context.currentTime;
            if (wait > 0) {
                unmuteTimer = window.setTimeout(function () {
                    unmuteTimer = 0;
                    muteSampled(false);
                }, wait * 1000 + 30);
            } else {
                muteSampled(false);
            }
        }

        function scheduleUpTo(until) {
            var factor = speedFactor();
            var now = context.currentTime;
            var click = controls.click && controls.click.checked;
            music.parts.forEach(function (notes, part) {
                var index = cursor.part[part];
                while (index < notes.length && origin + notes[index].start * factor < until) {
                    var note = notes[index];
                    var start = origin + note.start * factor;
                    var end = origin + Math.max(note.end, note.start + 0.05) * factor;
                    // A tab left in the background stalls the timer while the audio
                    // clock runs on. Notes whose moment has passed are let go rather
                    // than sounded together on the next pass.
                    if (partGains[part].gain.value > 0 && start >= now - LATE_TOLERANCE) {
                        if (sampled && partChannels[part] !== -1) {
                            var channel = partChannels[part];
                            synth.noteOn(channel, note.note, note.velocity, { time: Math.max(start, now) });
                            synth.noteOff(channel, note.note, { time: end });
                        } else if (note.percussion) {
                            makeTap(context, partGains[part], note, Math.max(start, now));
                        } else {
                            makeNote(context, partGains[part], note, Math.max(start, now), end);
                        }
                    }
                    index++;
                }
                cursor.part[part] = index;
            });
            if (click) {
                while (cursor.click < music.clicks.length && origin + music.clicks[cursor.click].start * factor < until) {
                    var at = origin + music.clicks[cursor.click].start * factor;
                    if (at >= now - LATE_TOLERANCE) {
                        makeClick(context, master, Math.max(at, now), music.clicks[cursor.click].strong);
                    }
                    cursor.click++;
                }
            } else {
                cursor.click = music.clicks.length;
            }
            if (controls.sayBars && controls.sayBars.checked && controls.sayBar) {
                while (cursor.bar < barTimes.length && origin + barTimes[cursor.bar].at * factor < until) {
                    var due = origin + barTimes[cursor.bar].at * factor;
                    if (due >= now - LATE_TOLERANCE) {
                        spokenTimers.push(window.setTimeout(controls.sayBar.bind(null, barTimes[cursor.bar].number),
                            Math.max(0, (due - now) * 1000)));
                    }
                    cursor.bar++;
                }
            } else {
                cursor.bar = barTimes.length;
            }
        }

        // The page gives each bar's start in crotchets from the top of the score,
        // so the bars of a run are measured from the first bar it plays.
        function timesOfBars(range, parsed) {
            if (parsed.bars && parsed.bars.length) {
                return parsed.bars.filter(function (bar) {
                    return bar.number >= range.start && bar.number <= range.end;
                });
            }
            var starts = data.midi.barStarts || {};
            var first = starts[range.start];
            if (typeof first !== "number" || !parsed.at) {
                return [];
            }
            var times = [];
            for (var number = range.start; number <= range.end; number++) {
                if (typeof starts[number] === "number") {
                    times.push({ number: number, at: parsed.at(starts[number] - first) });
                }
            }
            return times;
        }

        function settle(finished) {
            var done = whenDone;
            whenDone = null;
            once = false;
            if (done) {
                done(finished);
            }
        }

        function restart() {
            cursor = { part: music.parts.map(function () { return 0; }), click: 0, bar: 0 };
            silence(false);
            openGains();
            stopAt = origin + music.duration * speedFactor() + 0.6;
            timer = window.setInterval(tick, SCHEDULER_MS);
            tick();
        }

        function tick() {
            if (!playing) {
                return;
            }
            scheduleUpTo(context.currentTime + LOOKAHEAD_SECONDS);
            if (context.currentTime < stopAt) {
                return;
            }
            if (repeating() && !once) {
                origin = context.currentTime + GAP_BEFORE_REPEAT;
                restart();
                return;
            }
            playing = false;
            silence(false);
            // The read-aloud carries on by itself after a run it asked for.
            report("Finished playing " + label(target) + "." + (once ? "" : " Press " + buttonFor(target) + " to play it again."));
            settle(true);
        }

        function halted() {
            var item = target;
            run++;
            playing = false;
            pending = false;
            silence(true);
            settle(false);
            report("Playback stopped by the device. Press " + buttonFor(item) + " to start again.");
        }

        function repeating() {
            return Boolean(controls.repeat && controls.repeat.checked);
        }

        function remember(key, promise) {
            scores[key] = promise;
            order.push(key);
            while (order.length > REMEMBERED_RANGES) {
                delete scores[order.shift()];
            }
            return promise;
        }

        // The whole score is played with its repeats, the way it is performed, whichever
        // button asks for every bar; a shorter range is played as written, so it
        // sounds the bars on screen.
        function followsRepeats(range) {
            return Boolean(range.whole) || (range.start <= data.firstBar && range.end >= data.lastBar);
        }

        function fetchRange(start, end, repeats) {
            var key = start + "-" + end + (repeats ? "r" : "");
            if (scores[key]) {
                return scores[key];
            }
            return remember(key, fetch(data.midi.base + "?start=" + start + "&end=" + end + (repeats ? "&repeats=1" : ""))
                .then(function (response) {
                    if (!response.ok) {
                        var refused = new Error("the server refused the range");
                        refused.refused = true;
                        throw refused;
                    }
                    return response.arrayBuffer();
                })
                .then(function (buffer) {
                    return collect(parseMidi(buffer), data.midi.parts.length);
                })
                .catch(function (error) {
                    delete scores[key];
                    throw error;
                }));
        }

        function stop(spoken) {
            var wasSounding = playing || pending;
            run++;
            window.clearTimeout(loadingTimer);
            pending = false;
            playing = false;
            silence(true);
            settle(false);
            reflectButtons();
            // Stop answers every press, so a reader who cannot see the button knows
            // it reached the player whether or not anything was sounding.
            if (spoken) {
                report((wasSounding ? "Playback stopped. " : "") + capital(label(group)) + " ready to play.");
            }
        }

        function start(parsed, said) {
            music = parsed;
            barTimes = timesOfBars(target, parsed);
            playing = true;
            // The sampled instruments stay muted while notes from a stopped run are
            // still due, so a fresh run begins once those have passed.
            origin = Math.max(context.currentTime + 0.15, synth && sampledWanted() ? staleUntil + 0.1 : 0);
            restart();
            report(said + "Playing " + label(target) + ".");
        }

        // A note said before the state is a note the next message would wipe out, so
        // anything to say about the settings goes in front of the state itself.
        function play(range, note, done) {
            var said = typeof note === "string" ? note : "";
            if (!audio()) {
                if (done) {
                    done(false);
                }
                report(said + "This browser cannot play audio. Try a current version of Chrome, Edge, Firefox or Safari.");
                return;
            }
            stop(false);
            var mine = run;
            once = Boolean(done);
            whenDone = done || null;
            target = range;
            pending = true;
            var loadingSounds = sampledWanted() && !synth && !synthFailed;
            var loadingText = said + "Loading " + (loadingSounds ? "the instrument sounds and " : "") + label(range) + ".";
            show(loadingText);
            loadingTimer = window.setTimeout(function () {
                if (mine === run && pending) {
                    report(loadingText);
                }
            }, LOADING_ANNOUNCE_MS);
            var loaded = within(fetchRange(range.start, range.end, followsRepeats(range)), RANGE_WAIT_MS,
                function (resolve, reject) { reject(new Error("no answer")); });
            // A sound bank on a slow connection does not hold up the run: it plays
            // in simple tones and the instruments join the next run once loaded.
            var sounds = within(loadSampled(), SOUNDS_WAIT_MS, function (resolve) { resolve(null); });
            // The browser holds the audio clock until a gesture releases it, so
            // playback waits for the resume as well as for the file.
            Promise.all([loaded, resumed(), sounds]).then(function (results) {
                if (mine !== run) {
                    return;
                }
                window.clearTimeout(loadingTimer);
                pending = false;
                if (context.state !== "running") {
                    settle(false);
                    report(said + "Playback did not start. Press " + buttonFor(range) + " again.");
                    return;
                }
                // A range of rests still has a length, so it plays as silence with the
                // click and only a range holding nothing at all is refused.
                if (!results[0].duration && !results[0].parts.some(function (notes) { return notes.length; })) {
                    settle(false);
                    report("There is nothing to play in " + label(range) + ".");
                    return;
                }
                if (!results[0].matches) {
                    settle(false);
                    report("The audio for " + label(range) + " does not match the bars on this page. Reload the page and try again.");
                    return;
                }
                var fell = "";
                if (synthFailed && sampledWanted() && !toldFailed) {
                    toldFailed = true;
                    fell = "Instrument sounds did not load. Playing simple tones instead. ";
                } else if (!synth && !synthFailed && sampledWanted()) {
                    fell = "Instrument sounds are still loading. Playing simple tones for now. ";
                }
                start(results[0], said + fell);
            }, function (error) {
                if (mine !== run) {
                    return;
                }
                pending = false;
                settle(false);
                if (error && error.refused) {
                    report("The audio for " + label(range) + " did not load. Reload the page and try again.");
                } else if (error && error.arrived) {
                    report("The audio for " + label(range) + " could not be read. Reload the page and try again.");
                } else {
                    report("The audio for " + label(range) + " did not arrive. Check your connection and press " + buttonFor(range) + " again.");
                }
            });
        }

        function replayIfPlaying() {
            var said = reflectBalance() ? "Balance set to all parts equal. " : "";
            if (playing || pending) {
                // A run the read-aloud is waiting on keeps its caller when a setting
                // starts it again.
                var waitingOn = whenDone;
                whenDone = null;
                play(target, said, waitingOn || undefined);
            } else if (said) {
                report(said + capital(label(group)) + " ready to play.");
            }
        }

        // Each play button becomes the stop button for what it started, so the
        // reader finds Stop where they pressed Play.
        function soundingFrom(button) {
            if (!(playing || pending) || !target) {
                return false;
            }
            if (button === controls.playAll) {
                return Boolean(target.whole);
            }
            if (button === controls.playRange) {
                return Boolean(target.chosen);
            }
            return !target.whole && !target.chosen;
        }

        function reflectButtons() {
            [[controls.play, "Play this group"], [controls.playAll, "Play the whole score"], [controls.playRange, "Play these bars"]].forEach(function (pair) {
                var button = pair[0];
                if (!button) {
                    return;
                }
                var sounding = soundingFrom(button);
                if (button.classList) {
                    button.classList.toggle("sounding", sounding);
                }
                var label = (button.querySelector && button.querySelector(".label")) || button;
                label.textContent = sounding ? "Stop playback" : pair[1];
            });
        }

        if (controls.play) {
            controls.play.addEventListener("click", function () {
                if (soundingFrom(controls.play)) {
                    stop(true);
                } else {
                    play(group);
                }
            });
        }
        function playChosen() {
            var chosen = controls.chosenRange && controls.chosenRange();
            if (chosen) {
                play({ start: chosen.start, end: chosen.end, chosen: true });
            }
        }

        if (controls.playRange && controls.chosenRange) {
            controls.playRange.addEventListener("click", function () {
                if (soundingFrom(controls.playRange)) {
                    stop(true);
                    return;
                }
                playChosen();
            });
        }
        if (controls.playAll) {
            controls.playAll.addEventListener("click", function () {
                if (soundingFrom(controls.playAll)) {
                    stop(true);
                } else {
                    play(whole);
                }
            });
        }
        if (controls.stop) {
            controls.stop.addEventListener("click", function () { stop(true); });
        }
        [controls.speed, controls.voice, controls.forward, controls.click, controls.sampled].forEach(function (control) {
            if (control) {
                control.addEventListener("change", replayIfPlaying);
            }
        });
        reflectBalance();

        return {
            // Plays the range through once, ignoring Repeat playback, and resolves
            // true at its end or false if it is stopped or cannot play.
            playOnce: function (range) {
                return new Promise(function (resolve) { play(range, "", resolve); });
            },
            // A spoken stop says so and names what is ready to play next.
            stop: function (spoken) { stop(Boolean(spoken)); },
            // True while anything is playing or loading, whichever button started it.
            sounding: function () { return playing || pending; },
            // Plays the bars typed into From bar and To bar, or says what to type instead.
            playChosen: playChosen,
            groupChanged: function (next) {
                if (next === group) {
                    return;
                }
                group = next;
                // The whole score and a chosen range play on while the reader moves
                // through the bars, so only a group of its own stops when the page leaves it.
                if (target && (target.whole || target.chosen) && (playing || pending)) {
                    return;
                }
                var wasSounding = playing || pending;
                stop(false);
                if (wasSounding) {
                    report("Playback stopped. " + capital(label(group)) + " ready to play.");
                } else {
                    waiting();
                }
            }
        };
    };
    // Reading a file, laying its tracks against the parts and giving each part a
    // channel are checked on their own.
    window.TalkingScoresPlayer.reading = { parseMidi: parseMidi, collect: collect, assignChannels: assignChannels };
})();
