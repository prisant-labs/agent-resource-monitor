"""Builds the demo: the tool's own page in one file, on the sample PC of pc.py.

    python demo/build.py               build demo/index.html
    python demo/build.py --check       say whether the tracked file is up to date
    python demo/build.py --serve       open the real screen on the sample PC. Nothing can be stopped there
    python demo/build.py --site DIR    put the website and the demo together, as they are published.
                                       With --tag it stops when they do not show that version

The same code gives the same file on every PC, so the tests can build it again and compare.
"""

import argparse
import contextlib
import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

import pc as sample  # noqa: E402
from agent_resource_monitor import REPOSITORY, __version__, history, machine, origins, owners, screen, stop, store  # noqa: E402

PAGE = HERE / "index.html"
SITE = "https://projects.prisantlabs.com/agent-resource-monitor/"
COMMAND = "python demo/build.py"
# What api.js works out itself, because it changes when something ends.
WORKED_OUT = {"page", "tree", "commit", "ram", "cpu", "free", "free_estimated", "others"}

# The one thing the demo adds to the page.
LINE = """<div class="demo" role="note">
  <p><b>Demo of version {version}.</b> This PC is invented, so try anything, also Stop. Charts and activity stay as they are. Reload to start again.</p>
  <p><a href="{site}">About the tool</a> <a href="{repository}">Get it on GitHub</a></p>
</div>
"""
STYLE = """
.demo { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 20px; padding: 9px 20px; background: var(--ink); color: var(--page); font-size: 13.5px; }
.demo p { margin: 0; }
@media (min-width: 901px) { .side { height: calc(100vh - 38px); } }
.demo a { color: inherit; margin-right: 12px; white-space: nowrap; }
.demo a:focus-visible { outline-color: var(--page); }
"""
POLICY = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


# ---------- the data ----------

@contextlib.contextmanager
def tool(at_ms=sample.AT_MS, present=None):
    """The tool on the sample PC, with a database of its own. Gives (pc, monitor, database)."""
    with tempfile.TemporaryDirectory() as folder:
        pc = sample.PC(at_ms)
        path = Path(folder) / "monitor.db"
        with contextlib.closing(store.connect(path)) as con:
            sample.fill(con, pc)
            yield pc, sample.monitor(pc, lambda: store.connect(path), present), con


def tidy(value):
    """Figures as exact as the page shows them. Ties go up, whatever the last digits of a sum were.

    Processor use keeps more digits, because api.js adds it up and rounds the sum once more.
    """
    if isinstance(value, float):
        digits = 0 if abs(value) >= 1000 else 1 if abs(value) >= 10 else 2
        out = math.floor(value * 10 ** digits + 0.5 + 1e-6) / 10 ** digits
        return int(out) if out == int(out) else out
    if isinstance(value, dict):
        return {k: round(v, 4) if k == "cpu" and isinstance(v, float) else tidy(v) for k, v in value.items()}
    return [tidy(v) for v in value] if isinstance(value, (list, tuple)) else value


def answers(m, con):
    """Everything that api.js needs, taken from the real answers of the tool."""
    settings = m.settings()
    with _without_words(con):  # api.js applies the never-stop list, because a visitor can change it
        m.changes += 1
        page = m.page(fresh=True)
        there = m.latest[0]
        asked = {p["pid"]: m.ask(page["id"], p["pid"]) for r in page["rows"] for p in r["tree"]}
    m.last = None
    for row, shown in zip(there.owned, page["rows"]):
        apart(shown, row, there)
        shown.pop("others", None)
    for pid, answer in asked.items():
        apart(answer, there.part(pid), there)
    texts, says = {}, {}  # what the never-stop list is compared with, for each process
    for pid in asked:
        one = {**there.of[pid], "pids": [pid]}
        says[pid] = [texts.setdefault(t, len(texts)) for t in sorted(stop.texts(one, there, alone=True))]
    procs, helpers, found, use = [], {}, origins.find(there.procs, there.owned), m.latest[1]
    for pid, r in sorted(there.procs.items()):
        parent, (free, estimated) = owners.linked(there.procs, pid), m.uss_of(r)
        procs.append([pid, parent["pid"] if parent else None, r["ws"], free, int(estimated), machine.ft_to_ms(r["start"]) if r["start"] else None,
                      use.activity([pid])])

    def split(copies_of):
        """[pid, name of its helper, first process of its copy, what it does there, whether the name is a package]"""
        return [[p, name, top, part, int(bool(top) and bool(owners.package_from_cmdline(there.procs[top]["cmd"])))]
                for name, copies in copies_of.items() for top, pids in copies.items()
                for p, part in (origins.part_of(there.procs, pids) if top else dict.fromkeys(pids, "")).items()]
    for row in there.owned:
        if split(found.helpers(there.procs, row)):
            helpers["%s|%s" % stop.ident(row)] = split(found.helpers(there.procs, row))
    together = {}  # the same for all of ChatGPT and Codex, with where each process belongs
    for p, member in found.members.items():
        together.setdefault(member.name, {}).setdefault(member.copy, []).append(p)
    together = [[*one, *(getattr(found.members[one[0]], of) for of in ("origin", "role", "runtime"))] for one in split(together)]
    at_ms = page["at_ms"]
    servers = {r.broker: (machine.ft_to_ms(there.procs[r.broker]["start"]), there.procs[r.broker]["cmd"]) for r in found.runtimes if r.broker is not None}
    noted = m.read_jobs(servers, at_ms)  # with the numbers of the sessions, so that api.js knows which still run
    jobs = [[r.broker, r.origin, *stop.ident(found.of[r.broker]), {**shown, "jobs": [{**j, "session": n["session"]} for j, n in zip(shown["jobs"], noted[r.broker]["jobs"])]}]
            for r in found.runtimes if r.broker is not None for shown in [m._jobs(con, found, there.procs, there.owned, at_ms)[r.broker]]]
    # Every program once, and for each process which one it is. api.js puts them together for a row.
    programs, program_of = [], {}
    for r in page["rows"]:
        for one in m.describe(page["id"], r["kind"], r["key"])["programs"]:
            itself = {k: v for k, v in one.items() if k != "pids"}
            if itself not in programs:
                programs.append(itself)
            program_of |= dict.fromkeys(one["pids"], programs.index(itself))
    m.record("start")
    m.recording.thread.join()
    return tidy({
        "version": __version__, "page": {**page, "id": "demo"}, "settings": settings,
        "ask": {pid: {k: v for k, v in a.items() if k not in WORKED_OUT} for pid, a in asked.items()},
        "history": {days: m.history(days) for days in history.PERIODS}, "lines": m.lines(),
        "several": {"ends": screen.SERIES_ENDS, "too_old": screen.TOO_OLD, "risky": screen.RISKY_ROWS},
        "limits": {"own": stop.LIMITS["never-stop"], "below": stop.LIMITS["never-stop-below"], "word": store.MAX_WORD,
                   "alone": [stop.LIMITS["monitor"], stop.LIMITS["session-itself"]]},
        "used": stop.USED.replace("%.0f%%", "{}%"), "apps": stop.APPS, "consoles": sorted(stop.CONSOLES),
        "texts": list(texts), "says": says, "procs": procs, "helpers": helpers, "together": together, "jobs": jobs, "recording": m.recording.status(),
        "programs": programs, "program_of": program_of,
        "opens_nothing": sample.NOTHING_OPENS, "runtimes": [[r.pid, r.origin, r.broker] for r in found.runtimes], "opened": found.opened, "roles": origins.ROLES, "origins": origins.ORIGINS})


def apart(answer, target, there):
    """Tie the risks and cautions of an answer to the processes they come from, so that api.js can
    leave out what has ended since. What it does not know stays as it is."""
    if "risks" not in answer:
        return
    inside = {stop.CLAUDE_INSIDE: lambda r: stop._other_claude(r) and (target["kind"] != "session" or r["pid"] != target["pids"][0]),
              stop.CODEX_INSIDE: lambda r: r["name"] == "codex.exe", stop.WINDOW_INSIDE: owners.may_hold_work, stop.WINDOW_OF_APP: lambda r: owners.may_hold_work(r) and r["name"] != "claude.exe",
              stop.BASH_STARTED: lambda r: r["pid"] in owners.through_bash(there.procs, target["pids"])}
    answer["risks"] = [{"code": "below"} if r["code"] == "below"
                       else {**r, "of": [p for p in target["pids"] if inside[r["text"]](there.procs[p])]} if r["text"] in inside else r
                       for r in answer["risks"]]
    names = stop.named(target, there)
    said = names and names[0] % ", ".join(sorted(names[1]))
    used = stop.USED.split("%")[0]
    answer["cautions"] = [{"text": names[0].replace("%s", "{}"), "of": names[1]} if c == said else c
                          for c in answer["cautions"] if not c.startswith(used)]


@contextlib.contextmanager
def _without_words(con):
    con.execute("UPDATE setting SET key = 'held' WHERE key = 'never_stop'")
    try:
        yield
    finally:
        con.execute("UPDATE setting SET key = 'never_stop' WHERE key = 'held'")


# ---------- the page ----------

def _text(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _lines(data):
    """JSON with one line for each row and figure, so that a small change stays small in git."""
    def one(value):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")

    def some(value, deep):
        if deep and isinstance(value, dict) and value:
            return "{%s}" % ",\n".join("%s:%s" % (one(str(k)), some(v, deep - 1)) for k, v in value.items())
        if deep and isinstance(value, list) and value and isinstance(value[0], dict):
            return "[%s]" % ",\n".join(map(one, value))
        return one(value)
    return some(data, 3)


def render(data):
    """The page with its files inside. Fails when page.html is not built the way this expects."""
    web = ROOT / "agent_resource_monitor" / "web"
    html = _text(web / "page.html")
    scripts = re.findall(r'<script src="/([\w.-]+)" defer></script>\n', html)
    expected = [name[1:] for name in screen.FILES if name.endswith(".js")]
    if scripts != expected:
        raise SystemExit("page.html loads %s, but screen.FILES lists %s." % (scripts, expected))
    html = re.sub(r'<script src="/[\w.-]+" defer></script>\n', "", html)

    def put(before, after):
        nonlocal html
        if html.count(before) != 1:
            raise SystemExit("page.html should hold %s once." % before)
        html = html.replace(before, after)
    code = []
    for name in scripts:
        text = _text(HERE / "api.js") if name == "api.js" else _text(web / name)
        if "</script" in text:
            raise SystemExit("%s holds a closing script tag." % name)
        if name == "api.js":
            text += "\nconst api = sample(%s, Date.now, 400);\n" % _lines(data)
        code.append("<script>\n// ---------- %s\n%s</script>\n" % (name, text))
    put('<link rel="stylesheet" href="/page.css">\n', '<meta http-equiv="Content-Security-Policy" content="%s">\n<style>\n%s%s</style>\n' % (
        POLICY, _text(web / "page.css"), STYLE))
    put("<title>Agent Resource Monitor</title>", "<title>Agent Resource Monitor - demo with sample data</title>\n<!-- Built by: %s. Do not edit. -->" % COMMAND)
    put("<body>\n", "<body>\n" + LINE.format(version=data["version"], site=SITE, repository=REPOSITORY))
    put("</body>", "".join(code) + "</body>")
    return html


def build():
    with tool() as (_, m, con):
        return render(answers(m, con))


# ---------- the commands ----------

def serve():
    began = time.monotonic()
    at_ms = store.now_ms()
    ft = machine.FILETIME_EPOCH_S * owners.SECOND + at_ms * 10_000
    with tool(at_ms, lambda: ft + int((time.monotonic() - began) * owners.SECOND)) as (_, m, _):
        screen.serve(print, print, monitor=m)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="say whether demo/index.html is up to date")
    what.add_argument("--serve", action="store_true", help="open the real screen on the sample PC")
    what.add_argument("--site", metavar="DIR", type=Path, help="put the website and the demo together")
    parser.add_argument("--tag", help="with --site: the version that is published, such as v0.4.0")
    args = parser.parse_args()
    if args.tag is not None and not (args.site and shows(args.tag)):
        raise SystemExit("The demo and the code do not show the version %s, or --site is missing." % args.tag)
    if args.serve:
        return serve()
    if args.site:
        return site(args.site)
    html = build()
    if args.check:
        if not PAGE.exists() or _text(PAGE) != html:
            raise SystemExit("demo/index.html is out of date. Run: " + COMMAND)
        return print("demo/index.html is up to date.")
    PAGE.write_text(html, encoding="utf-8", newline="\n")
    return print("Built demo/index.html, %d KB, version %s." % (len(html.encode("utf-8")) // 1024, __version__))


def shows(tag):
    """Whether the code and the built demo are both of the version with this tag."""
    return tag == "v" + __version__ and re.fullmatch(r"v\d+\.\d+\.\d+", tag) is not None and "Demo of version %s." % __version__ in _text(PAGE)


def site(folder):
    """The website at the top, the demo below it, and the pictures. The version goes into the page."""
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit("%s is not empty." % folder)
    shutil.copytree(ROOT / "site", folder, dirs_exist_ok=True)
    shutil.copytree(ROOT / "docs" / "images", folder / "images", ignore=shutil.ignore_patterns("*.json"))
    (folder / "demo").mkdir()
    shutil.copy(PAGE, folder / "demo" / "index.html")
    index = folder / "index.html"
    index.write_text(_text(index).replace("{version}", __version__), encoding="utf-8", newline="\n")
    print("Put the website together in %s." % folder)


if __name__ == "__main__":
    main()
