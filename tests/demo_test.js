// Runs demo/api.js outside a browser. Reads {data, steps} and answers with what each step gave.
// A step is [request, ...what is given to it]. tests/test_demo.py compares the answers.
"use strict";

const path = require("path");
const vm = require("vm");
const fs = require("fs");
const list = require(path.join(__dirname, "..", "agent_resource_monitor", "web", "list.js"));
const sample = require(path.join(__dirname, "..", "demo", "api.js"));

function requests() {  // what the page can ask for, from the page's own file
  const code = fs.readFileSync(path.join(__dirname, "..", "agent_resource_monitor", "web", "api.js"), "utf8");
  const context = { location: { hash: "" }, sessionStorage: { getItem: () => null, setItem() {} }, history: {}, fetch() {} };
  return vm.runInNewContext(code + "\nObject.keys(api)", context);
}

async function main() {
  const { data, runs, later } = JSON.parse(fs.readFileSync(0, "utf8"));
  const out = [];
  for (const steps of runs) {
    let passed = 0;
    const api = sample(data, () => data.page.at_ms + later + passed), answers = [];
    for (const [request, ...given] of steps) {
      if (request === "pass") {  // time, and no request
        passed += given[0];
        continue;
      }
      answers.push(await api[request](...given).then((answer) => ({ answer }), (e) => ({ error: e.message })));
    }
    out.push(answers);
  }
  const { rows } = await sample(data, () => data.page.at_ms).page(), boxes = rows.filter(list.canTick);
  const ticks = { boxes: boxes.map(list.id), plain: list.plainRows([{ items: rows.map((row) => ({ row })) }], () => false).map(list.id), told: boxes.map((r) => list.told(r, rows)) };
  process.stdout.write(JSON.stringify({ ticks, page: [...requests()], demo: Object.keys(sample(data, Date.now)), runs: out }));
}

main();
