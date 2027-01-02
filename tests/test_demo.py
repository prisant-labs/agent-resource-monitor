"""The demo is up to date, its sample PC is complete, and it answers like the real tool.

Everything runs on the sample PC of demo/pc.py. When one of these fails after a change, the message
says what to do. Usually it is: add an example to demo/pc.py, then run `python demo/build.py`.
"""

import getpass
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from agent_resource_monitor import __version__, capture, codex_jobs, history, machine, origins, owners, paths, sessions, stop, store

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))
import build  # noqa: E402

NODE = shutil.which("node")
ADD = "Add one in demo/pc.py, then run: " + build.COMMAND

# Columns and fields that are empty on purpose, with the reason. Everything else needs an example.
EMPTY_COLUMNS = {"activity.title": "no code writes it, so that forget-titles does not have to delete it there"}
EMPTY_FIELDS = {
    "ask.app": "one process belongs to no app of its own",
    "ask.detail": "one process has none",
    "page.combined.origins[].jobs": "read only after a person turns codex_jobs on. The test of the settings does",
    "page.recorder.totals_ms": "set only while the recorder keeps failing, and then the page is mostly empty",
}
# Names of user folders that the built file may hold. All of them are invented.
USERS = {"demo"}


def not_here(*args, **kwargs):
    raise AssertionError("The demo must never read the PC that builds it.")


def setUpModule():
    """One sample PC for all tests here. Every way to the real PC is blocked while it is built."""
    global world, pc, monitor, con, data, real
    blocked = [mock.patch.object(machine, name, not_here) for name in (
        "read", "read_processes", "read_gpu", "bash_parents", "totals", "memory_totals", "cpu_totals", "wall_ft", "uss_mb", "hold", "notify", "_powershell",
        "drive_sort", "file_description", "start_explorer")]
    blocked += [mock.patch.object(machine, "awake_clock", lambda: 0), mock.patch.object(sessions, "read", not_here)]
    blocked += [mock.patch.object(paths, name, not_here) for name in ("data_dir", "db_path", "log_path", "lock_path", "own_files", "claude_sessions_dir")]
    for b in blocked:
        b.start()
        unittest.addModuleCleanup(b.stop)
    world = build.tool()
    pc, monitor, con = world.__enter__()
    unittest.addModuleCleanup(world.__exit__, None, None, None)
    real = monitor.page(fresh=True)
    data = build.answers(monitor, con)


def drawn():
    """The number of a page of the sample PC as it is, which the tool still knows."""
    global real
    if real["id"] not in monitor.starts:  # other tests have drawn many pages since
        real = monitor.page(fresh=True)
    return real["id"]


def ask(pid):
    """The tool's own answer about one process of the sample PC as it is."""
    return monitor.ask(drawn(), pid)


def empty(value):
    """Nothing to see. False and 0 count too, or a new yes-or-no field could be No everywhere and look complete."""
    return not value


def fields(value, path, found):
    """{path: whether it ever has a value}, over every row and every process."""
    if isinstance(value, dict):
        for k, v in value.items():
            of = path + "." + ("*" if re.search(r"[|]|^\d", str(k)) else str(k))
            found[of] = found.get(of, False) or not empty(v)
            fields(v, of, found)
    elif isinstance(value, (list, tuple)):
        for v in value:
            fields(v, path + "[]", found)
    return found


class UpToDate(unittest.TestCase):
    def test_the_tracked_demo_is_what_the_code_builds(self):
        same = build.PAGE.exists() and build._text(build.PAGE) == build.render(data)
        self.assertTrue(same, "demo/index.html is out of date. Run: " + build.COMMAND)

    def test_it_says_which_version_it_shows(self):
        self.assertIn("Demo of version %s." % __version__, build._text(build.PAGE))

    def test_a_released_version_has_pictures_of_this_demo(self):
        if ".dev" in __version__:
            return  # between versions the pictures may be older
        import pictures
        self.assertEqual(pictures.made_from(), pictures.fingerprint(), "The pictures show an older demo. Run: python demo/pictures.py")


    def test_only_the_version_of_the_tag_is_published(self):
        with mock.patch.object(build, "__version__", "1.2.3"), mock.patch.object(build, "_text", lambda path: "Demo of version 1.2.3."):
            self.assertEqual([build.shows(t) for t in ("v1.2.3", "v1.2.4", "1.2.3", "")], [True, False, False, False])
        with mock.patch.object(build, "__version__", "1.2.3"), mock.patch.object(build, "_text", lambda path: "Demo of version 1.2.2."):
            self.assertFalse(build.shows("v1.2.3"), "the built demo is older than the code")
        with mock.patch.object(build, "__version__", "1.3.0.dev0"), mock.patch.object(build, "_text", lambda path: "Demo of version 1.3.0.dev0."):
            self.assertFalse(build.shows("v1.3.0.dev0"))

    def test_the_figures_on_the_website_are_those_of_the_sample(self):
        text = (ROOT / "site" / "index.html").read_text(encoding="utf-8")

        def gb(mb):
            return "%.1f GB" % (mb / 1024) if mb >= 1024 else "%.0f MB" % mb
        rows = {r["label"]: r for r in real["rows"] if r["kind"] != "codex" or len(r["tree"]) > 9}
        checkout, dark, codex = rows["Fix the checkout flow"], rows["Add dark mode to the reader"], rows["Codex"]
        wanted = {
            "Claude session, working. %s, %.0f%% of the processor" % (gb(checkout["commit"]), checkout["cpu"]),
            "Claude session, idle for %d days. %s" % (round(dark["idle_ms"] / store.DAY_MS), gb(dark["commit"])),
            "%d helpers that it started. %s" % (sum(h["copies"] for h in codex["helpers"] if h["name"] != owners.CODEX_ITSELF), gb(codex["commit"])),
            "Your own windows. %s" % gb(rows["Google Chrome"]["commit"]),
            "and they still run. %s" % gb(real["groups"]["leftovers"]),
            "a few of the %d processes" % sum(len(r["tree"]) for r in real["rows"]),
            "%s, %.0f%% of CPU" % (gb(checkout["commit"]), checkout["cpu"])}  # the drawing for a narrow window
        picture = "Below, %.1f of %.0f GB are committed" % (real["memory"]["commit_used"] / 1024, real["memory"]["commit_limit"] / 1024)
        self.assertEqual({w for w in wanted | {picture} if w not in text}, set(), "site/index.html shows other figures than the sample PC")
        self.assertIn(picture, (ROOT / "README.md").read_text(encoding="utf-8"), "the README describes another picture")
        self.assertIn("Fifty processes are called node.exe", text)
        self.assertIn(sum(p["name"] == "node.exe" for r in real["rows"] for p in r["tree"]), range(45, 56))


class Complete(unittest.TestCase):
    def test_every_column_has_a_value(self):
        missing = []
        for table, in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY 1").fetchall():
            for column, in con.execute("SELECT name FROM pragma_table_info(?)", (table,)).fetchall():
                filled = con.execute("SELECT 1 FROM %s WHERE %s IS NOT NULL AND %s != 0 LIMIT 1" % (table, column, column)).fetchone()
                if (table + "." + column in EMPTY_COLUMNS) == bool(filled):
                    missing.append(table + "." + column)
        self.assertEqual(missing, [], "These columns have no value in the sample, or have one although EMPTY_COLUMNS says no. " + ADD)

    def test_every_field_of_every_answer_has_a_value(self):
        found = {}
        for name in ("page", "settings", "lines"):
            fields(data[name], name, found)
        fields({k: v for k, v in data["recording"]["result"].items() if k != "figures"}, "recording", found)  # a figure is seldom missing
        for name in ("ask", "history"):
            for answer in data[name].values():
                fields(answer, name, found)
        for row in real["rows"]:
            fields(monitor.describe(drawn(), row["kind"], row["key"]), "describe", found)
        missing = [f for f, filled in sorted(found.items()) if not filled and f not in EMPTY_FIELDS]
        self.assertEqual(missing, [], "These fields are empty everywhere in the sample. " + ADD)
        self.assertEqual([f for f in EMPTY_FIELDS if found.get(f) is not False], [], "EMPTY_FIELDS is out of date")

    def seen(self, words, found, what):
        self.assertEqual([w for w in words if w not in found], [], "The sample PC has no example of this %s. %s" % (what, ADD))

    def test_every_kind_of_row_and_leftover(self):
        kinds = {k for k, in con.execute("SELECT kind FROM owner")} | {r["kind"] for r in real["rows"]}
        self.seen(owners.KINDS, kinds, "kind of row")
        self.seen(set(owners.KINDS) - {"small"}, {r["kind"] for r in real["rows"]}, "kind of row in the list")
        self.seen(owners.LEFTOVER_KINDS, {r["detail"] for r in real["rows"] if r["kind"] == "leftover"}, "kind of leftover")
        self.seen(owners.APPS, {r["app"] for r in real["rows"]}, "app")

    def test_every_way_that_codex_was_started_and_part_of_it(self):
        c = real["combined"]
        self.seen(origins.ORIGINS, {o["origin"] for o in c["origins"]}, "launcher of Codex")
        self.seen(origins.ROLES, {p["role"] for o in c["origins"] for p in o["parts"]}, "part of ChatGPT and Codex")
        self.seen(origins.ACTIVITY, {a for h in c["helpers"] for a in origins.ACTIVITY if h[a]}, "activity of a helper")
        self.assertTrue(any(r["procs"] < r["of"] and r["kind"] == "program" for o in c["origins"] for r in o["rows"]), "The sample PC needs a row of which only a part counts")

    def test_every_status_of_a_session(self):
        status = {r["status"] for r in real["rows"] if r["kind"] == "session"}
        self.seen([*sessions.STATUSES, None], status, "status of a session")
        self.assertTrue(status - {*sessions.STATUSES, None}, "The sample PC needs a session with a status that the tool does not know")

    def test_every_risk_and_limit(self):
        asked = [ask(p["pid"]) for r in real["rows"] for p in r["tree"]]
        for of, what in ((real["rows"], "row"), (asked, "process")):
            risks = {risk["code"] for t in of if not t["problems"] for risk in t["risks"]}
            self.seen(stop.RISKS, risks, "risk of stopping a " + what)
        problems = {p for t in [*real["rows"], *asked] for p in t["problems"]}
        self.seen(stop.LIMITS.values(), problems, "limit")
        self.assertEqual(problems - set(stop.LIMITS.values()), set())

    def test_every_event_activity_and_outcome(self):
        self.seen(store.EVENTS, {k for k, in con.execute("SELECT kind FROM event")}, "event")
        self.seen(store.ACTIVITIES, {k for k, in con.execute("SELECT kind FROM activity")}, "activity")
        self.seen(stop.OUTCOMES, {k for k, in con.execute("SELECT outcome FROM activity WHERE kind = 'stop'")}, "outcome of a stop")

    def test_every_setting(self):
        self.assertEqual([s["key"] for s in data["settings"]["numbers"]], list(store.NUMBER_SETTINGS))
        self.assertTrue(data["settings"]["never_stop"], "The sample needs a word on the never-stop list")
        self.assertTrue(any(s["value"] != s["default"] for s in data["settings"]["numbers"]), "The sample needs a changed setting")
        self.assertEqual(data["settings"]["files"], build.sample.OWN_FILES)

    def test_slowdowns_of_each_sort(self):
        past = store.slowdowns(con, 0, pc.at_ms)
        self.seen(("cpu", "ram", "cpu+ram"), {s["why"] for s in past}, "slowdown")
        self.assertTrue(any(s["running"] for s in past), "The sample needs a slowdown that is still running")
        self.assertTrue(any(c["script"] for s in past for c in s["causes"]), "The sample needs a slowdown with the name of a script")

    def test_every_period_of_the_history_is_full(self):
        for days, answer in data["history"].items():
            covered = (answer["steps"][-1]["to"] - answer["steps"][0]["from"]) / store.DAY_MS
            self.assertGreater(covered, 0.95 * days)
            self.assertTrue(any(b["from"] > a["to"] for a, b in zip(answer["steps"], answer["steps"][1:])), "It needs a time without samples")
        self.assertEqual(list(data["history"]), list(history.PERIODS))


class NothingPrivate(unittest.TestCase):
    def test_no_folder_or_name_of_a_real_person(self):
        """The whole build ran while every way to the real PC was blocked. This looks at the result."""
        text = build._text(build.PAGE)
        for _ in range(3):  # a script in JSON in a script: undo what doubles the backslashes
            text = text.replace("\\\\", "\\")
        self.assertEqual(set(re.findall(r"(?i)[a-z]:[\\/]+users[\\/]+([^\\/\"' ]+)", text)) - USERS, set())
        name = getpass.getuser()
        if name.lower() not in USERS | {"user", "runner"}:
            self.assertIsNone(re.search(r"(?i)\b%s\b" % re.escape(name), text))
        self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.(?:com|net|org|io)\b")


@unittest.skipUnless(NODE, "needs Node, which the tool itself does not")
class LikeTheRealTool(unittest.TestCase):
    """demo/api.js imitates what the server does after a click. Here both do the same."""
    LATER = 3 * store.DAY_MS + 12_345

    def play(self, *runs):
        done = subprocess.run([NODE, str(ROOT / "tests" / "demo_test.js")], input=json.dumps({"data": data, "runs": runs, "later": self.LATER}),
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def alike(self, demo, tool, path="", slack=0.0):
        """The same, but for figures that were rounded on the way."""
        if isinstance(tool, (int, float)) and not isinstance(tool, bool) and isinstance(demo, (int, float)):
            if tool > 1e12:
                demo -= self.LATER
            self.assertLessEqual(abs(demo - tool), slack + 0.06 + abs(tool) * 0.002, path)
        elif isinstance(tool, dict) and isinstance(demo, dict):
            self.assertEqual(set(demo), {str(k) for k in tool}, path)
            for k, v in tool.items():
                self.alike(demo[str(k)], v, "%s.%s" % (path, k), slack)
        elif isinstance(tool, (list, tuple)) and isinstance(demo, list):
            self.assertEqual(len(demo), len(tool), path)
            for i, v in enumerate(tool):
                self.alike(demo[i], v, "%s[%d]" % (path, i), slack)
        else:
            self.assertEqual(demo, tool, path)

    def without_never(self, t):
        return {k: v for k, v in t.items() if k not in ("risks", "cautions", "others")} if t["problems"] else t

    def pages(self, demo, tool, slack=0.0):
        rows = [[self.without_never(r) for r in p["rows"]] for p in (demo, tool)]
        self.alike({**demo, "rows": rows[0], "id": ""}, {**tool, "rows": rows[1], "id": ""}, "page", slack)

    def test_every_request_of_the_page_has_an_answer(self):
        out = self.play()
        self.assertEqual(sorted(out["demo"]), sorted(out["page"]), "demo/api.js must answer what web/api.js can ask")

    def test_the_first_page_and_every_question(self):
        pids = [p["pid"] for r in real["rows"] for p in r["tree"]]
        page, settings, lines, one, seven, ninety, *asked = self.play([
            ["page"], ["settings"], ["lines"], *(["history", d] for d in history.PERIODS), *(["ask", "demo", p] for p in pids)])["runs"][0]
        self.pages(page["answer"], real)
        self.alike(settings["answer"], monitor.settings())
        self.alike(lines["answer"], monitor.lines())
        for answer, days in zip((one, seven, ninety), history.PERIODS):
            self.alike(answer["answer"], monitor.history(days), "history", 0.6)
        for pid, answer in zip(pids, asked):
            self.alike({**answer["answer"], "page": ""}, {**ask(pid), "page": ""}, "ask %d" % pid)

    def test_nothing_opens_here_and_both_say_so(self):
        session = next(r for r in real["rows"] if r["kind"] == "session" and r["folder"])
        whats = [{"what": "folder", "kind": "session", "key": session["key"]}, {"what": "program", "pid": next(r for r in real["rows"] if r["label"] == "slack.exe")["tree"][0]["pid"]}, {"what": "data"}]
        for what, demo in zip(whats, self.play([["open", {**what, "page": "demo"}] for what in whats])["runs"][0]):
            with self.assertRaises(store.Refused) as caught:
                monitor.open(**what, **({} if what["what"] == "data" else {"page": drawn()}))
            self.assertEqual(demo, {"error": str(caught.exception)})
            self.assertIn("invented", demo["error"])

    def test_what_the_programs_of_a_row_are(self):
        rows = [{"kind": r["kind"], "key": r["key"]} for r in real["rows"]]
        *answers, unknown = self.play([*(["describe", "demo", r] for r in rows), ["describe", "demo", {"kind": "session", "key": "x"}]])["runs"][0]
        for row, demo in zip(rows, answers):
            self.assertEqual(demo["answer"], monitor.describe(drawn(), **row), row)
        self.assertEqual(unknown, {"error": "This page did not show it."})
        every = [p for a in answers for p in a["answer"]["programs"]]
        for what, some in (("without a path", [not p["path"] for p in every]), ("with a description", [p["text"] for p in every]), ("that says nothing", [p["path"] and not (p["text"] or p["usual"]) for p in every])):
            self.assertTrue(any(some), "The sample PC needs a program " + what)
        checkout = next(r for r in real["rows"] if r["label"] == "Fix the checkout flow")
        browsers = [p["pid"] for p in checkout["tree"] if p["name"] == "chrome-headless-shell.exe"]
        *_, before, _, after = self.play([["describe", "demo", checkout], ["stop", "demo", {"kind": "process", "pid": next(p["pid"] for p in checkout["tree"] if p["cpu"] > 3)}], ["describe", "demo", checkout]])["runs"][0]
        self.assertEqual([sorted(q for p in a["answer"]["programs"] if p["name"] == "chrome-headless-shell.exe" for q in p["pids"]) for a in (before, after)], [sorted(browsers), []])

    def after(self, gone):
        """The real page once these processes are gone, from a PC on which they never were."""
        kept = pc.rows
        pc.rows = [r for r in kept if r["pid"] not in gone]
        try:
            monitor.last = None
            return monitor.page(fresh=True)
        finally:
            pc.rows = kept
            monitor.page(fresh=True)  # what the next question is about

    def test_a_stop_changes_the_page_as_a_real_one_does(self):
        def row(label):
            return next(r for r in real["rows"] if r["label"] == label)
        codex = next(r for r in real["rows"] if r["kind"] == "codex" and len(r["tree"]) > 9)
        checkout = row("Fix the checkout flow")
        script = next(p for p in checkout["tree"] if p["name"] == "node.exe" and p["cpu"] > 3)
        parts = [script["pid"], next(p for p in codex["tree"] if p["name"] == "python.exe")["pid"], next(p for p in codex["tree"] if p["depth"] == 1 and p["name"] == "cmd.exe")["pid"],
                 row("Google Chrome")["tree"][-1]["pid"]]
        targets = [row(label) for label in ("Add dark mode to the reader", "chatgpt.exe", "Google Chrome (headless)", "Firefox", "Check the links", "Review the open pull requests",
                                            "Preview the landing page")] + [checkout, codex]
        targets += [{"kind": "process", "pid": p} for p in parts]
        runs = self.play(*([["stop", "demo", {k: t[k] for k in ("kind", "key", "pid") if k in t}], ["page"]] for t in targets))["runs"]
        for t, (stopped, page) in zip(targets, runs):
            tree = t["tree"] if "tree" in t else ask(t["pid"])["tree"]
            tool, demo, answer = self.after({p["pid"] for p in tree}), page["answer"], stopped["answer"]
            with self.subTest(t.get("label") or t["pid"]):
                self.assertEqual((answer["outcome"], answer["ended"], answer["problems"]), ("stopped", len(tree), []))
                self.assertAlmostEqual(answer["commit_mb"], sum(p["commit"] for p in tree), delta=3)
                about = ("kind", "key", "label", "commit", "ram", "cpu", "tree", "free", "free_estimated", "problems", "risks", "cautions", "others")
                for part, slack in (("memory", 25), ("groups", 8)):
                    self.alike(demo[part], tool[part], part, slack)
                self.together(demo["combined"], tool["combined"])
                left = {stop.ident(r): self.without_never(r) for r in tool["rows"]}
                # A helper whose session is gone becomes a row of its own on a real PC, and only there.
                self.assertLessEqual({stop.ident(r) for r in demo["rows"]}, set(left))
                for r in map(self.without_never, demo["rows"]):
                    was = left[stop.ident(r)]
                    ages = [[{k: v for k, v in h.items() if k not in ("newest", "oldest")} for h in x.get("helpers", ())] for x in (r, was)]
                    ages = [sorted(a, key=lambda h: h["name"]) for a in ages]
                    self.alike({**{k: r[k] for k in about if k in r}, "helpers": ages[0]}, {**{k: was[k] for k in about if k in was}, "helpers": ages[1]},
                               r["label"], 4)

    def together(self, demo, tool):
        """The summary of ChatGPT and Codex. Its rows and helpers are sorted by size, which can be the same for two."""
        def tidy(c):
            named = {**c, "helpers": sorted(({k: v for k, v in h.items() if k not in ("newest", "oldest")} for h in c["helpers"]), key=lambda h: h["name"])}
            named["origins"] = [{**o, "rows": sorted(o["rows"], key=stop.ident)} for o in c["origins"]]
            return named
        self.alike(tidy(demo), tidy(tool), "combined", 8)
        for one, other in ((demo, tool), *zip(demo["helpers"] and sorted(demo["helpers"], key=lambda h: h["name"]), sorted(tool["helpers"], key=lambda h: h["name"]))):
            for count in ("procs", "copies", "runtimes", "measured", "estimated", "launchers", "browsers", "active", "quiet", "unknown"):
                self.assertEqual(one.get(count), other.get(count), count)

    def test_a_question_after_a_stop_names_only_what_is_left(self):
        rows = {r["label"]: r for r in real["rows"]}
        checkout, links, pulls = rows["Fix the checkout flow"], rows["Check the links"], rows["Review the open pull requests"]
        script = next(p for p in checkout["tree"] if p["name"] == "node.exe" and p["cpu"] > 3)
        gone = [t["pid"] for t in links["tree"]] + [p["pid"] for p in ask(script["pid"])["tree"]]
        questions = [pulls["tree"][0]["pid"], next(p for p in pulls["tree"] if p["name"] == "bash.exe")["pid"], checkout["tree"][-1]["pid"], script["pid"]]
        *_, page, again, a, b, c, over = self.play([
            ["stop", "demo", {"kind": "session", "key": links["key"]}], ["stop", "demo", {"kind": "process", "pid": script["pid"]}],
            ["neverStop", True, "headless"], ["neverStop", True, "check the links"], ["page"], ["stop", "demo", {"kind": "session", "key": links["key"]}],
            *(["ask", "demo", p] for p in questions)])["runs"][0]
        now = {r["label"]: r for r in page["answer"]["rows"]}
        self.assertEqual([now[label]["problems"] for label in ("Fix the checkout flow", "Review the open pull requests")], [[], []])
        self.assertEqual(again["answer"]["outcome"], "refused")
        self.assertEqual(over, {"error": "This process is not running any more."})
        kept, words = pc.rows, monitor.settings()["never_stop"]
        pc.rows = [r for r in kept if r["pid"] not in gone]
        try:
            monitor.page(fresh=True)
            drawn = next(reversed(monitor.starts))
            for pid, demo in zip(questions, (a, b, c)):
                self.alike({**demo["answer"], "page": ""}, {**monitor.ask(drawn, pid), "page": ""}, "ask %d" % pid)
        finally:
            pc.rows = kept
            monitor.page(fresh=True)
        self.assertEqual(monitor.settings()["never_stop"], words)

    def ticks(self):
        out = self.play()["ticks"]
        return {k: [tuple(key.split("|", 1)) for key in v] if k != "told" else v for k, v in out.items()}

    def test_only_a_row_without_a_risk_has_a_box(self):
        def accepted(row):
            try:
                return bool(monitor.ask_several(drawn(), [{"kind": row["kind"], "key": row["key"]}]))
            except store.Refused:
                return False
        ticks = self.ticks()
        can = [(r["kind"], r["key"]) for r in real["rows"] if not r["problems"] and accepted(r)]
        self.assertEqual(sorted(ticks["boxes"]), sorted(can))
        labels = {(r["kind"], r["key"]): r["label"] for r in real["rows"]}
        self.assertEqual(sorted(labels[k] for k in ticks["plain"]), ["Add dark mode to the reader", "Clean up old test data", "Clean up old test data",
                                                                    "Compare three print layouts", "Sketch the garden sensor", "Untitled session"])
        self.assertTrue({k for k, _ in ticks["boxes"]} == {"session", "leftover"} and "session" in {k for k, _ in set(ticks["boxes"]) - set(ticks["plain"])}, ADD)
        told = [t.split(" ")[0] for t in ticks["told"] if t]
        self.assertTrue(told.count("session") >= 3 and told.count("number") >= 2, "two sessions and two leftovers that read the same. " + ADD)
        by = {r["started_by"] for r in real["rows"] if (r["kind"], r["key"]) in ticks["plain"]}
        self.assertEqual(by, {"claude-desktop", "cli"}, ADD)

    def test_no_row_that_can_be_ticked_was_started_from_another_one(self):
        """Or the end of one row of a series would change another one."""
        drawn()
        there, boxes = monitor.latest[0], set(self.ticks()["boxes"])
        rows = [o for o in there.owned if stop.ident(o) in boxes]
        self.assertEqual(len(rows), len(boxes))
        for row in rows:
            self.assertEqual({stop.ident(there.of[p]) for p in there.others(row)} & boxes, set(), row["label"])

    def test_the_lines_of_a_series_have_the_fields_of_a_real_one(self):
        class Held:
            over = False

            def __init__(self, row):
                self.row = row

            def exited(self, wait_s=0.0):
                return self.over

            def end(self):
                self.over = True

            def close(self):
                pass
        some = [{"kind": k, "key": key} for k, key in self.ticks()["boxes"][:3]]
        with build.tool() as (_, m, _), mock.patch.object(stop.run, "__defaults__", (None, Held, pc.uss)):
            page, lines = m.page(), []
            m.only = {r["tree"][0]["pid"] for r in page["rows"] if {"kind": r["kind"], "key": r["key"]} in some}  # the sample PC lets nothing else be stopped
            question = m.ask_several(page["id"], some)["question"]

            def say(line):
                lines.append(line)
                if line.get("row") == 1 and "outcome" in line:
                    m.call_off(question)
            m.stop_several(question, some, say, lambda: False)
        whole, off = self.play([["askSeveral", "demo", some], ["stopSeveral", "several-1", some]],
                               [["askSeveral", "demo", some], ["callOff", "several-1"], ["stopSeveral", "several-1", some], ["stopSeveral", "several-1", some]])["runs"]
        demo = [x for x in whole[1]["answer"] if x.get("row") != 2]
        self.assertEqual([set(x) for x in demo], [set(x) for x in lines])
        self.assertEqual([(x.get("row"), x.get("outcome"), x.get("ended")) for x in demo], [(x.get("row"), x.get("outcome"), x.get("ended")) for x in lines])
        self.assertEqual((lines[-1]["end"], lines[-1]["left"]), ("called-off", [2]))
        self.assertEqual(off[2]["answer"], [{**lines[-1], "left": [0, 1, 2]}])
        with self.assertRaises(store.Refused) as caught:
            monitor.stop_several("several-1", some, None, None)
        self.assertEqual(off[3], {"error": str(caught.exception)}, "a question can be confirmed once")

    def test_an_answer_to_a_stop_has_the_fields_of_a_real_one(self):
        class Held:
            def exited(self, wait_s=0.0):
                return self.over

            over = False

            def end(self):
                self.over = True

            def close(self):
                pass
        target = next(r for r in real["rows"] if r["kind"] == "leftover")
        monitor.page(fresh=True)
        there = monitor.latest[0]
        row = next(o for o in there.owned if stop.ident(o) == stop.ident(target))
        con.execute("SAVEPOINT before")
        try:
            answer = stop.run(con, stop.ident(row), stop.identity(row, there), lambda: (there.procs, there.owned), lambda root: (None, None), pc.me,
                              hold=lambda r: Held(), uss_of=pc.uss)
        finally:
            con.execute("ROLLBACK TO before")
            con.execute("RELEASE before")
        demo = self.play([["stop", "demo", {"kind": target["kind"], "key": target["key"]}]])["runs"][0][0]["answer"]
        self.assertEqual(set(demo), set(answer) - {"pids", "seen"} | {"still_there"})  # Monitor.stop makes one of the two
        self.assertEqual((demo["outcome"], demo["ended"]), (answer["outcome"], answer["ended"]))

    def test_settings_and_the_never_stop_list(self):
        def numbers(answer):
            return {s["key"]: s["value"] for s in answer["numbers"]}
        steps = [["setting", "idle_hours", 40], ["setting", "warn_commit_pct", 95], ["setting", "idle_hours", 0], ["setting", "title_days", 3],
                 ["neverStop", True, " Workshop "], ["neverStop", True, "workshop"], ["neverStop", True, "  "], ["neverStop", False, "payroll"],
                 ["neverStop", False, "payroll", True], ["settings"], ["page"], ["setting", "codex_jobs", 1], ["neverStop", True, "e"], ["page"]]
        out, shown = self.play(steps)["runs"][0], []
        con.execute("SAVEPOINT before")
        try:
            for step, demo in zip(steps, out):
                name, *given = step
                work = {"setting": monitor.change_setting, "neverStop": lambda add, word, confirm=None: monitor.change_never_stop(add, word, confirm),
                        "settings": monitor.settings, "page": lambda: monitor.page(fresh=True)}[name]
                try:
                    with self.one_connection():
                        tool = {"answer": work(*given)}
                except store.Refused as e:
                    tool = {"error": str(e)}
                with self.subTest(step):
                    if name != "page":
                        self.alike(demo, tool)
                        continue
                    for r, was in zip(demo["answer"]["rows"], tool["answer"]["rows"]):
                        self.assertEqual((r["label"], r["problems"]), (was["label"], was["problems"]))
                    jobs = [[o["jobs"] for o in a["answer"]["combined"]["origins"]] for a in (demo, tool)]
                    self.alike(*jobs, "jobs")
                    shown.append([s for of in jobs[1] for s in of or ()])
                    self.assertEqual([demo["answer"][k] for k in ("idle_hours", "warn_pct")], [tool["answer"][k] for k in ("idle_hours", "warn_pct")])
        finally:
            con.execute("ROLLBACK TO before")
            con.execute("RELEASE before")
            monitor.last = None
        self.assertEqual(shown[0], [], "off until a person turns it on")
        self.assertEqual([s["found"] for s in shown[1]], ["linked"])  # tests/test_codex_jobs.py has the others
        self.assertEqual({j["status"] for s in shown[1] for j in s["jobs"]}, {*codex_jobs.STATUSES, "unknown"} - {"queued"}, "and jobs of each status")
        self.assertEqual({(j["live"], j["name"] is not None) for s in shown[1] for j in s["jobs"]}, {(True, True), (False, True), (False, False)})
        self.assertNotIn("invented task", json.dumps(shown))

    def test_a_recording(self):
        asked = ["recording"], ["record", "start"], ["pass", 5_000], ["recording"], ["record", "start"], ["record", "cancel"], ["record", "start"], ["pass", 40_000], ["recording"], \
            ["pass", 700_000], ["recording"]
        none, first, some, again, cancelled, second, done, gone = [a["answer"] for a in self.play(asked)["runs"][0]]
        self.assertEqual([a["state"] for a in (none, first, some, again, cancelled, second, done, gone)], ["none", "running", "running", "running", "cancelled", "running", "done", "none"])
        self.assertEqual([a["id"] for a in (none, first, some, again, cancelled, second, done, gone)], [0, 1, 1, 1, 1, 2, 2, 2])
        tool = monitor.recording.status()
        self.alike({**done, "id": 0}, {**tool, "id": 0}, "recording", 0.6)
        for one in (none, first, some, cancelled, gone):
            self.assertEqual((set(one), one["result"]), (set(tool), None))
        self.assertEqual((set(some["last"]), some["covered_s"]), (set(done["result"]["steps"][0]), 5))
        result = done["result"]
        self.assertEqual(set(result["hints"]), set(capture.HINTS) - {"calm", "unowned"}, "The sample needs a recording with these")
        self.assertEqual({w for t in result["tools"] for w in capture.CHANGES if t[w]}, set(capture.CHANGES), "and tools of each kind")
        self.assertTrue(result["late"] and result["figures"]["pages_in"]["missing_s"], "The sample needs a late step and one without a figure")

    def one_connection(self):
        """Let the tool use the connection whose changes are taken back afterwards."""
        class Same:
            def __getattr__(self, name):
                return getattr(con, name)

            def close(self):
                pass

            def execute(self, sql, *more):  # inside a savepoint no transaction can begin or end
                return con.execute("SELECT 1" if sql in ("BEGIN IMMEDIATE", "COMMIT", "ROLLBACK") else sql, *more)
        return mock.patch.object(monitor, "connect", Same)


if __name__ == "__main__":
    unittest.main()
