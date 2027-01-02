// Everything the page asks for goes through here, so another host for the page changes one file.
"use strict";

const api = (() => {
  // The token arrives after the # and is taken out of the address bar at once. The browser's
  // history keeps it, but it stops working when the screen closes. A reload finds it
  // in sessionStorage, which belongs to this tab and this port only.
  const given = location.hash.slice(1);
  if (given) {
    sessionStorage.setItem("token", given);
    history.replaceState(null, "", location.pathname);
  }
  const token = given || sessionStorage.getItem("token") || "";

  // `until` ends a request that takes too long. A browser has few connections to one server, and a stop needs one.
  function options(body, until) {
    const out = { headers: { "X-Monitor-Token": token }, signal: until };
    if (body) {
      out.method = "POST";
      out.headers["Content-Type"] = "application/json";
      out.body = JSON.stringify(body);
    }
    return out;
  }

  async function ask(path, body, until) {
    let answer, data;
    try {
      answer = await fetch(path, options(body, until));
      data = await answer.json();
    } catch (e) {
      if (until && until.aborted) throw Object.assign(new Error("It took too long."), { late: true });
      if (answer) throw e;
      throw Object.assign(new Error("closed"), { closed: true });
    }
    if (!answer.ok) throw refusal(answer, data);
    return data;
  }

  const refusal = (answer, data) => new Error(answer.status === 403 ? "This page has no access. Open the screen again from the command line." : data.error || "The request failed.");

  // Stop the rows of a question that was confirmed. The answer is one line of JSON for each thing that happens, and
  // `say` gets each one when it arrives. Ending the request calls off the rest, so it ends on every way out of here:
  // after an error of the page, the series must not go on unseen. `ending` is an AbortController, so that others can do it too.
  async function stopSeveral(question, rows, say, ending) {
    try {
      let answer;
      try {
        answer = await fetch("/api/stop-several", options({ question, rows }, ending.signal));
      } catch {
        throw Object.assign(new Error("closed"), { closed: !ending.signal.aborted });
      }
      // Only after this answer is it certain that nothing has begun. After any other error, a stop may be under way.
      if (!answer.ok) throw Object.assign(refusal(answer, await answer.json()), { refused: true });
      const reader = answer.body.pipeThrough(new TextDecoderStream()).getReader(), lines = [];
      for (let rest = ""; ;) {
        const { done, value } = await reader.read();
        if (done) return lines;
        const whole = (rest + value).split("\n");
        rest = whole.pop();  // a line can arrive in pieces
        for (const text of whole) {
          lines.push(JSON.parse(text));
          if (say) say(lines[lines.length - 1]);
        }
      }
    } finally {
      ending.abort();
    }
  }

  return {
    page: (fresh) => ask(fresh ? "/api/page?fresh" : "/api/page"),
    alive: () => ask("/api/alive"),
    ask: (page, pid) => ask("/api/ask", { page, pid }),
    stop: (page, target, accept) => ask("/api/stop", { page, kind: target.kind, key: target.key, accept }),
    cancel: (page, target) => ask("/api/cancel", { page, kind: target.kind, key: target.key }),
    askSeveral: (page, rows) => ask("/api/ask-several", { page, rows }),
    cancelSeveral: (question) => ask("/api/cancel-several", { question }),
    callOff: (question, until) => ask("/api/call-off", { question }, until),
    stopSeveral,
    view: (choices) => ask("/api/view", choices),
    history: (days) => ask("/api/history/" + days),
    lines: () => ask("/api/lines"),
    recording: () => ask("/api/record"),
    record: (what, id) => ask("/api/record", { do: what, id }),
    open: (what, until) => ask("/api/open", what, until),
    describe: (page, target, until) => ask("/api/describe", { page, kind: target.kind, key: target.key }, until),
    settings: () => ask("/api/settings"),
    setting: (key, value) => ask("/api/setting", { key, value }),
    neverStop: (add, word, confirm) => ask("/api/never-stop", { add, word, confirm }),
  };
})();

if (typeof module !== "undefined") module.exports = api;
