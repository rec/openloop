const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const template = readFileSync("auth/remite.ax.to/player.html", "utf8");
const script = Array.from(template.matchAll(/<script>([\s\S]*?)<\/script>/g))[1][1]
  .replaceAll("$$", () => "$");

function player(storage = { setItem(key, value) { this[key] = value; },
                            getItem(key) { return this[key] ?? null; },
                            removeItem(key) { delete this[key]; } }) {
  let now = 0;
  const sent = [];
  const audio = Object.assign(new EventTarget(), {
    dataset: { feedback: "/feedback.cgi" }, paused: false, seeking: false,
    currentTime: 50, readyState: 4
  });
  const window = Object.assign(new EventTarget(), { localStorage: storage });
  const controls = new Map([
    ["img", new EventTarget()],
    ["input", new EventTarget()],
    [".waveform-votes", { getContext: () => null }]
  ]);
  const waveform = { dataset: { src: "waveform.svg" }, querySelector: key => controls.get(key) };
  const document = Object.assign(new EventTarget(), {
    querySelector: key => key === "audio" ? audio : waveform,
    getElementById: () => new EventTarget()
  });
  runInNewContext(script, {
    window, document, ResizeObserver: class { observe() {} },
    HTMLMediaElement: { HAVE_FUTURE_DATA: 3 },
    crypto: { randomUUID }, performance: { now: () => now },
    fetch: (_url, options) => {
      sent.push(JSON.parse(options.body));
      return Promise.resolve({ ok: false });
    }
  });
  return {
    audio, document, window, storage, sent,
    emit(target, type, properties) {
      target.dispatchEvent(Object.assign(new Event(type), properties));
    },
    advance(ms) { now += ms; }
  };
}

for (const exit of ["pause", "pagehide", "openloop-player-close"]) {
  test(`checkpoints and ${exit} count each second once`, () => {
    const p = player();
    p.emit(p.audio, "play");
    p.emit(p.audio, "playing");
    p.advance(9999);
    p.emit(p.audio, "timeupdate");
    assert.equal(p.sent.length, 1);
    p.advance(1);
    p.emit(p.audio, "timeupdate");
    p.advance(2000);
    p.document.visibilityState = "hidden";
    p.emit(p.document, "visibilitychange");
    assert.equal(p.audio.paused, false);
    p.advance(3000);
    p.emit(exit === "pause" ? p.audio : p.window, exit);
    p.emit(p.window, "pagehide");

    assert.deepEqual(p.sent.map(e => e.action), ["play", "checkpoint", "checkpoint", "stop"]);
    assert.deepEqual(p.sent.slice(1, 3).map(e => e.played_seconds), [10, 2]);
    assert.ok(p.sent.slice(1, 3).every(e => !("position_seconds" in e)));
    assert.equal(p.sent[3].played_seconds, 15);
    assert.equal(p.sent[3].played_delta_seconds, 3);
    assert.equal(new Set(p.sent.slice(1).map(e => e.receipt)).size, 3);
    assert.deepEqual(player(p.storage).sent, p.sent.slice(1));
  });
}

test("back and forward cache time is excluded after restoring the page", () => {
  const p = player();
  p.emit(p.audio, "play");
  p.emit(p.audio, "playing");
  p.advance(4000);
  p.emit(p.window, "pagehide", { persisted: true });
  p.advance(30000);
  p.emit(p.window, "pageshow", { persisted: true });
  p.advance(2000);
  p.emit(p.audio, "pause");
  assert.deepEqual(p.sent.map(e => e.action), ["play", "checkpoint", "stop"]);
  assert.equal(p.sent[2].played_seconds, 6);
  assert.equal(p.sent[2].played_delta_seconds, 2);
});
