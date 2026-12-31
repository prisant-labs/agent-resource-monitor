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
  async function ask(path, body, until) {
    const options = { headers: { "X-Monitor-Token": token }, signal: until };
    if (body) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let answer, data;
    try {
      answer = await fetch(path, options);
      data = await answer.json();
    } catch (e) {
      if (until && until.aborted) throw Object.assign(new Error("It took too long."), { late: true });
      if (answer) throw e;
      throw Object.assign(new Error("closed"), { closed: true });
    }
    if (answer.status === 403) throw new Error("This page has no access. Open the screen again from the command line.");
    if (!answer.ok) throw new Error(data.error || "The request failed.");
    return data;
  }

  return {
    page: (fresh) => ask(fresh ? "/api/page?fresh" : "/api/page"),
    alive: () => ask("/api/alive"),
    ask: (page, pid) => ask("/api/ask", { page, pid }),
    stop: (page, target, accept) => ask("/api/stop", { page, kind: target.kind, key: target.key, accept }),
    cancel: (page, target) => ask("/api/cancel", { page, kind: target.kind, key: target.key }),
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
