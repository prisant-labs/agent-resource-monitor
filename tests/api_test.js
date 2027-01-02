// Tests for the answer of a series in web/api.js, which arrives line by line. tests/test_list.py runs this file with Node.
"use strict";

const assert = require("node:assert/strict");
Object.assign(globalThis, { location: { hash: "#secret", pathname: "/" }, sessionStorage: { setItem() {}, getItem: () => null }, history: { replaceState() {} } });
const api = require("../agent_resource_monitor/web/api.js");

const ROWS = [{ kind: "session", key: "s1" }];
let sent;

// A server that sends these pieces. Without `open`, the answer ends after the last one. Like a browser, it ends when it is aborted.
function serves(pieces, { open = false, status = 200 } = {}) {
  globalThis.fetch = async (path, options) => {
    sent = { path, options };
    const body = new ReadableStream({
      start(to) {
        for (const piece of pieces) to.enqueue(typeof piece === "string" ? new TextEncoder().encode(piece) : piece);
        if (!open) return to.close();
        return options.signal.addEventListener("abort", () => { try { to.error(new DOMException("ended", "AbortError")); } catch { /* it has ended */ } });
      },
    });
    return new Response(body, { status });
  };
}

async function run(say) {
  const ending = new AbortController();
  const out = await api.stopSeveral("several-1", ROWS, say, ending).then((lines) => ({ lines }), (error) => ({ error }));
  return { ...out, ended: ending.signal.aborted };
}

const tests = {
  async "what is sent"() {
    serves(['{"end":null}\n']);
    await run();
    assert.deepEqual([sent.path, sent.options.method, sent.options.headers["X-Monitor-Token"], JSON.parse(sent.options.body)],
      ["/api/stop-several", "POST", "secret", { question: "several-1", rows: ROWS }]);
  },
  async "a cut in a line, and two lines in one piece"() {
    const heard = [];
    serves(['{"row":0,"beg', 'ins":true}\n{"row":0,"outcome":"stopped"}\n{"e', 'nd":null}\n']);
    const { lines, ended } = await run((line) => heard.push(line));
    assert.deepEqual(lines, [{ row: 0, begins: true }, { row: 0, outcome: "stopped" }, { end: null }]);
    assert.deepEqual([heard, ended], [lines, true]);
  },
  async "a cut in a letter of two bytes"() {
    const bytes = new TextEncoder().encode('{"text":"é"}\n'), at = bytes.indexOf(0xc3) + 1;
    serves([bytes.slice(0, at), bytes.slice(at)]);
    assert.deepEqual((await run()).lines, [{ text: "é" }]);
  },
  async "an answer that stops in the middle gives what has arrived"() {
    serves(['{"row":0,"begins":true}\n{"row":0,"outc']);
    assert.deepEqual((await run()).lines, [{ row: 0, begins: true }]);
  },
  async "each line is heard when it arrives, and aborting ends it"() {
    serves(['{"row":0,"begins":true}\n'], { open: true });
    const ending = new AbortController(), heard = [];
    await assert.rejects(api.stopSeveral("several-1", ROWS, (line) => { heard.push(line); setTimeout(() => ending.abort(), 10); }, ending));
    assert.equal(heard.length, 1);
  },
  async "an error of the page ends the request, or the server would go on unseen"() {
    serves(['{"row":0,"begins":true}\n'], { open: true });
    const { error, ended } = await run(() => { throw new Error("the page is broken"); });
    assert.deepEqual([error.message, ended], ["the page is broken", true]);
  },
  async "a refusal says why, and a monitor that is gone is told apart"() {
    serves(['{"error":"Another series is running."}'], { status: 400 });
    const refused = await run();
    assert.deepEqual([refused.error.message, refused.error.refused, refused.error.closed, refused.ended], ["Another series is running.", true, undefined, true]);
    serves(['{"error":"refused"}'], { status: 403 });
    assert.match((await run()).error.message, /no access/);
    globalThis.fetch = async () => { throw new TypeError("no connection"); };
    const gone = (await run()).error;
    assert.deepEqual([gone.closed, gone.refused], [true, undefined]);
  },
  async "an answer that breaks before its first line is no refusal, because a row may have begun"() {
    globalThis.fetch = async () => new Response(new ReadableStream({ start(to) { to.error(new TypeError("network error")); } }), { status: 200 });
    const { error } = await run();
    assert.deepEqual([error.message, error.refused, error.closed], ["network error", undefined, undefined]);
  },
  async "ending it before the answer does not say that the monitor is gone"() {
    globalThis.fetch = (path, { signal }) => new Promise((_, fail) => { signal.addEventListener("abort", () => fail(new DOMException("ended", "AbortError"))); });
    const ending = new AbortController(), answer = api.stopSeveral("several-1", ROWS, null, ending);
    ending.abort();
    await assert.rejects(answer, (e) => e.closed === false && !e.refused);
  },
};

(async () => {
  for (const [name, test] of Object.entries(tests)) {
    try {
      await test();
    } catch (e) {
      console.error("FAILED: " + name + "\n" + e.message);
      process.exitCode = 1;
    }
  }
  console.log(Object.keys(tests).length + " tests ran");
})();
