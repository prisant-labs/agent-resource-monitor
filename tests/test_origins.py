"""What ChatGPT and Codex use together: which processes count, once each, and what started them."""

import copy
import json
import random
import unittest

from agent_resource_monitor import origins as R
from agent_resource_monitor import owners as O
from agent_resource_monitor import machine, screen, stop, store, usage

from .helpers import HOUR, MCP, NOW, SECOND, database, proc, reading, session, table
from .test_records import take

NPX = 'cmd.exe /d /s /c "npx -y @playwright/mcp@latest"'
BROKER = "node.exe app-server-broker.mjs serve"
SERVER = "codex.exe app-server"
CLAUDE = proc(500, 100, "claude.exe", 6)
FILES = [session(CLAUDE, "sample-claude", title="Catalogue cleanup")]


def helper(pid, parent, age, cmd=NPX):
    """One copy of a helper the way Windows starts it, with 10 MB committed for each process."""
    return [proc(pid, parent, "cmd.exe", age, cmd), proc(pid + 1, pid, "conhost.exe", age), proc(pid + 2, pid, "node.exe", age, "node.exe server.js")]


# An invented PC with three copies that Codex started, one that Claude started itself, and one program that has nothing to do with it.
DESKTOP = [proc(200, 100, "chatgpt.exe", 9), proc(201, 200, "node.exe", 8, "node.exe local-bridge.js"), proc(210, 200, "codex.exe", 8, SERVER), *helper(220, 210, 7)]
DETACHED = [proc(300, 9999, "node.exe", 4, BROKER), proc(310, 300, "codex.exe", 3, SERVER), *helper(320, 310, 2)]
HOSTED = [CLAUDE, proc(510, 500, "codex.exe", 4, SERVER), *helper(520, 510, 3), *helper(540, 500, 2)]
OTHER = proc(600, 100, "node.exe", 3, "node.exe unrelated.js")
PC = [*DESKTOP, *DETACHED, *HOSTED, OTHER]
IN_IT = {"desktop": {200, 201, 210, 220, 221, 222}, "unknown": {300, 310, 320, 321, 322}, "claude": {510, 520, 521, 522}}


def look(*rows, files=()):
    procs = table(*rows)
    owned, _ = O.assign(procs, list(files), NOW)
    return procs, owned, R.find(procs, owned)


def by_origin(found):
    out = {}
    for p, m in found.members.items():
        out.setdefault(m.origin, set()).add(p)
    return out


def half(row):
    return row["ws"] / 2, False


def page_of(procs, files=FILES, uss_of=half, con=None, at_s=0, path=None):
    m = screen.Monitor(connect=(lambda: store.connect(path)) if path else (lambda: store.connect()), read=lambda: reading(procs, at_s=at_s),
                       read_sessions=lambda: (list(files), 0, set()), uss_of=uss_of, only=set(), me=-1)
    return m, m._draw(con, reading(procs, at_s=at_s), O.assign(procs, list(files), NOW, monitor_pid=-1)[0])


class TheExample(unittest.TestCase):

    def test_the_page_shows_three_copies_in_fifteen_processes(self):
        with database() as con:
            _, page = page_of(table(*PC), con=con)
        c = page["combined"]
        self.assertEqual((c["procs"], c["commit"], c["ws"], c["copies"], c["runtimes"]), (15, 150, 120, 3, 3))
        playwright, = c["helpers"]
        self.assertEqual([playwright[k] for k in ("name", "copies", "procs", "commit")], ["@playwright/mcp", 3, 9, 90])
        self.assertEqual(playwright["origins"], {"desktop": 1, "claude": 1, "unknown": 1})
        self.assertEqual([(o["origin"], o["procs"], o["commit"], o["copies"]) for o in c["origins"]], [("desktop", 6, 60, 1), ("claude", 4, 40, 1), ("unknown", 5, 50, 1)])
        self.assertEqual((c["measured"], c["estimated"], c["procs"]), (13, 0, 15), "the two programs were not asked, and that is said")
        rows = {(r["kind"], r["key"]): r for r in page["rows"]}
        parts = {(o["origin"], r["key"]): (r["procs"], r["of"]) for o in c["origins"] for r in o["rows"]}
        self.assertEqual(parts, {("desktop", "210-%d" % DESKTOP[2]["start"]): (4, 4), ("desktop", "chatgpt.exe"): (1, 1), ("desktop", "node.exe"): (1, 2),
                                 ("claude", "sample-claude"): (4, 8), ("unknown", "300-%d" % DETACHED[0]["start"]): (5, 5)})
        for o in c["origins"]:
            for r in o["rows"]:
                self.assertEqual(r["of"], len(rows[r["kind"], r["key"]]["tree"]), "it leads to a row of the list")
        copies = {r["kind"]: sum(h["copies"] for h in r.get("helpers", ()) if h["name"] == "@playwright/mcp") for r in page["rows"]}
        self.assertEqual({k: n for k, n in copies.items() if n}, {"codex": 1, "session": 1, "leftover": 1})

    def test_exactly_these_processes_and_each_once(self):
        procs, _, found = look(*PC, files=FILES)
        self.assertEqual(by_origin(found), IN_IT)
        self.assertEqual(sum(procs[p]["priv"] for p in found.members), 150)
        self.assertEqual({p: m.role for p, m in found.members.items() if m.role != "helper"},
                         {200: "app", 201: "bridge", 210: "codex", 300: "wrapper", 310: "codex", 510: "codex"})

    def test_what_the_recorder_stores(self):
        with database() as con:
            ts = take(con, reading(table(*PC)), FILES)
            got = con.execute("SELECT kind, name, copies, procs, commit_mb FROM helper_sample JOIN owner ON owner_id = id WHERE ts_ms = ? ORDER BY 1, 2", (ts,)).fetchall()
        both = [(O.CODEX_ITSELF, 1, 1, 10.0), ("@playwright/mcp", 1, 3, 30.0)]
        self.assertEqual(got, [(kind, *h) for kind in ("codex", "leftover", "session") for h in sorted(both)], "the broker is no helper")

    def test_nothing_that_a_stop_uses_is_changed(self):
        procs = table(*PC)
        owned, _ = O.assign(procs, FILES, NOW)
        before = copy.deepcopy((procs, owned))
        found = R.find(procs, owned)
        use = usage.Usage()
        R.view(found, procs, use, {}, machine.ft_to_ms)
        for o in owned:
            found.helpers(procs, o)
        self.assertEqual((procs, owned), before)

    def test_the_summary_can_never_be_a_target(self):
        with database() as con:
            m, page = page_of(table(*PC), con=con)
        self.assertEqual(set(m.drawn[page["id"]]), {stop.ident(r) for r in page["rows"] if r["kind"] != "monitor"})
        self.assertFalse({"combined", *R.ORIGINS} & {kind for kind, _ in m.drawn[page["id"]]})
        text = json.dumps(page["combined"])
        for word in ("problems", "risks", "pid", "Catalogue", "app-server", "npx -y"):
            self.assertNotIn(word, text)


class Membership(unittest.TestCase):

    def test_the_order_of_the_table_does_not_matter(self):
        rows = [*PC, proc(530, 522, "codex.exe", 2, SERVER), *helper(531, 530, 1)]
        wanted = None
        for seed in range(12):
            random.Random(seed).shuffle(rows)
            procs, owned, found = look(*rows, files=FILES)
            got = found.members, {name: sorted(copies) for o in owned if o["kind"] == "session" for name, copies in found.helpers(procs, o).items()}
            wanted = wanted or got
            self.assertEqual(got, wanted)
        self.assertEqual(wanted[1]["@playwright/mcp"], [520, 531])

    def test_a_codex_inside_a_helper_is_no_second_runtime(self):
        procs, _, found = look(*DESKTOP, proc(230, 222, "codex.exe", 2, "codex.exe exec"), *helper(231, 230, 1))
        self.assertEqual([r.pid for r in found.runtimes], [210])
        self.assertEqual({m.copy for m in found.members.values() if m.role == "helper"}, {220, 231})
        self.assertNotIn(230, [p for p, m in found.members.items() if m.role == "helper"])
        self.assertEqual(sorted(p for p, m in found.members.items() if m.copy == 220), [220, 221, 222])

    def test_two_servers_in_one_session_are_two_copies_and_one_stored_row(self):
        rows = [*HOSTED, proc(550, 500, "codex.exe", 2, SERVER), *helper(560, 550, 1)]
        with database() as con:
            ts = take(con, reading(table(*rows)), FILES)
            self.assertEqual(con.execute("SELECT name, copies, procs, commit_mb FROM helper_sample WHERE ts_ms = ? ORDER BY 1", (ts,)).fetchall(),
                             [("@playwright/mcp", 2, 6, 60), (O.CODEX_ITSELF, 1, 2, 20)], "Codex itself has no copies")
            _, page = page_of(table(*rows), con=con)
        self.assertEqual((page["combined"]["runtimes"], page["combined"]["copies"], page["combined"]["procs"]), (2, 2, 8))

    def test_a_session_that_codex_started_is_not_part_of_it(self):
        inner = proc(240, 210, "claude.exe", 2)
        procs, _, found = look(*DESKTOP, inner, *helper(241, 240, 1), files=[session(inner, "inner")])
        self.assertEqual(set(found.members), IN_IT["desktop"])
        self.assertEqual(found.opened, {240: "desktop"})
        # The same without a session file: it is counted in the row of Codex, and still is another program.
        _, owned, found = look(*DESKTOP, inner)
        self.assertEqual(set(found.members), IN_IT["desktop"])
        self.assertIn(240, next(o for o in owned if o["kind"] == "codex")["pids"])

    def test_a_browser_that_a_person_uses_stays_out_and_one_that_a_tool_drives_counts(self):
        mine, driven = proc(250, 210, "chrome.exe", 1, "chrome.exe http://x"), proc(260, 222, "chrome.exe", 1, "chrome.exe --headless")
        with database() as con:
            _, page = page_of(table(*DESKTOP, mine, proc(251, 250, "chrome.exe", 1, "chrome.exe --type=renderer"), driven), con=con)
        c = page["combined"]
        self.assertEqual((c["procs"], c["origins"][0]["opened"]), (7, ["chrome.exe"]))
        h, = c["helpers"]
        self.assertEqual([h[k] for k in ("copies", "procs", "launchers", "browsers", "launcher_commit", "browser_commit")], [1, 4, 2, 1, 20, 10])

    def test_the_apps_other_children_are_named_and_not_counted(self):
        _, _, found = look(*DESKTOP, proc(270, 200, "code.exe", 1), proc(271, 270, "node.exe", 1), proc(272, 200, "codex-screen-reader.exe", 1), proc(273, 272, "conhost.exe", 1))
        self.assertEqual({p: found.members[p].role for p in (272, 273)}, {272: "bridge", 273: "bridge"})
        self.assertEqual((found.opened, 271 in found.members), ({270: "desktop"}, False))

    def test_the_monitor_never_counts(self):
        procs = table(*DESKTOP, proc(280, 210, "pythonw.exe", 1), proc(281, 280, "codex.exe", 1))
        owned, _ = O.assign(procs, [], NOW, monitor_pid=280)
        self.assertEqual(set(R.find(procs, owned).members), IN_IT["desktop"])


class WhatStartedIt(unittest.TestCase):

    def origin(self, *rows, files=()):
        _, _, found = look(*rows, files=files)
        return found

    def test_a_terminal_is_evidence_and_a_name_is_not(self):
        shell = [proc(700, 100, "windowsterminal.exe", 9), proc(701, 700, "pwsh.exe", 9)]
        cli = proc(702, 701, "node.exe", 8, 'node.exe "C:\\x\\node_modules\\@openai\\codex\\bin\\codex.js"')
        found = self.origin(*shell, cli, proc(703, 702, "codex.exe", 8, "codex.exe"), *helper(710, 703, 7))
        self.assertEqual(by_origin(found), {"standalone": {702, 703, 710, 711, 712}}, "the shell is not part of it, and what npm starts it with is")
        self.assertEqual(by_origin(self.origin(*shell, proc(703, 701, "codex.exe", 8))), {"standalone": {703}})
        self.assertEqual(by_origin(self.origin(proc(703, 100, "codex.exe", 8))), {"unknown": {703}}, "Explorer alone does not say that a person typed it")
        self.assertEqual(by_origin(self.origin(proc(701, 9999, "pwsh.exe", 9), proc(703, 701, "codex.exe", 8))), {"unknown": {703}}, "nobody knows what started this shell")
        self.assertEqual(by_origin(self.origin(proc(704, 100, "code.exe", 9), proc(703, 704, "codex.exe", 8))), {"unknown": {703}})

    def test_lookalikes_do_not_count(self):
        found = self.origin(proc(720, 100, "mycodex.exe", 5, SERVER), proc(721, 100, "codex-tools.exe", 5), proc(722, 100, "pwsh.exe", 5, "pwsh.exe -c codex.exe app-server"),
                            proc(723, 100, "chatgpt-notes.exe", 5), proc(724, 100, "node.exe", 5, "node.exe other.js app-server-broker.mjs serve"),
                            *helper(730, 100, 5), proc(740, 100, "msedge.exe", 5, "msedge.exe http://codex.exe"))
        self.assertEqual((found.members, found.runtimes, found.opened), ({}, [], {}))

    def test_the_whole_chain_of_the_plugin(self):
        """Its broker starts a shell, that the small program of npm, and that Codex."""
        chain = [proc(801, 800, "cmd.exe", 5, 'cmd.exe /d /s /c "codex app-server"'), proc(802, 801, "conhost.exe", 5),
                 proc(803, 801, "node.exe", 5, 'node.exe "C:\\x\\node_modules\\@openai\\codex\\bin\\codex.js" app-server'), proc(804, 803, "codex.exe", 5, SERVER)]
        broker = proc(800, 9999, "node.exe", 5, 'node.exe "C:\\x y\\app-server-broker.mjs" serve --endpoint pipe:x')
        found = self.origin(broker, *chain)
        self.assertEqual(by_origin(found), {"unknown": {800, 801, 802, 803, 804}})
        self.assertEqual((found.runtimes[0].broker, found.runtimes[0].launcher), (800, None))
        # A broker that serves something else too is not only there for Codex.
        found = self.origin(broker, *chain, proc(805, 800, "python.exe", 5))
        self.assertEqual((set(found.members), found.runtimes[0].broker), ({803, 804}, None))
        found = self.origin({**broker, "cmd": "node.exe broker.js serve"}, *chain)
        self.assertEqual(set(found.members), {803, 804}, "another script is not the broker of the plugin")

    def test_a_shell_above_it_can_be_anybodys(self):
        rows = [CLAUDE, proc(505, 500, "bash.exe", 5), proc(510, 505, "codex.exe", 4, "codex.exe exec")]
        found = self.origin(*rows, files=FILES)
        self.assertEqual((by_origin(found), found.runtimes[0].launcher), ({"claude": {510}}, 500))

    def test_claude_without_a_session_file(self):
        self.assertEqual(by_origin(self.origin(*HOSTED)), {"claude": IN_IT["claude"]})

    def test_a_detached_one_stays_uncertain_at_any_age(self):
        for minutes in (1, 29, 31, 6000):
            rows = [{**r, "start": NOW - minutes * 60 * SECOND + r["pid"]} for r in DETACHED]
            procs, owned, found = look(*rows)
            self.assertEqual(by_origin(found), {"unknown": IN_IT["unknown"]}, minutes)
            self.assertEqual({o["kind"] for o in owned if 310 in o["pids"]}, {"leftover" if minutes > 30 else "codex"}, "its row changes as before")


class BrokenAncestry(unittest.TestCase):

    def test_a_reused_parent_number_lends_no_identity(self):
        late = {**CLAUDE, "start": NOW - HOUR}
        _, _, found = look(late, proc(510, 500, "codex.exe", 4, SERVER), files=[session(late)])
        self.assertEqual(by_origin(found), {"unknown": {510}})

    def test_a_circle_and_a_missing_command_end_the_walk(self):
        same = NOW - 5 * HOUR
        ring = [proc(900, 902, "cmd.exe", start=same), proc(901, 900, "codex.exe", start=same), proc(902, 901, "node.exe", start=same)]
        _, _, found = look(*ring)
        self.assertLessEqual(set(found.members), {900, 901, 902})
        self.assertIn(901, found.members)
        _, _, found = look(proc(300, 9999, "node.exe", 4, ""), proc(310, 300, "codex.exe", 3, ""), proc(320, 310, "node.exe", 2, ""))
        self.assertEqual({p: m.name for p, m in found.members.items()}, {310: O.CODEX_ITSELF, 320: "node.exe"})

    def test_a_parent_from_git_bash(self):
        claude, shell = CLAUDE, proc(505, 500, "bash.exe", 5)
        lost = proc(510, 9999, "codex.exe", 4, SERVER)
        for claim, wanted in (({510: 505}, "claude"), ({}, "unknown"), ({510: 600}, "unknown")):  # the last one started later, so it cannot be
            procs = table(claude, shell, dict(lost), OTHER)
            O.adopt(procs, claim)
            found = R.find(procs, O.assign(procs, FILES, NOW)[0])
            self.assertEqual(found.members[510].origin, wanted, claim)


class Figures(unittest.TestCase):

    def test_the_shape_of_a_busy_day(self):
        rows, pid = [proc(200, 100, "chatgpt.exe", 9), proc(210, 200, "codex.exe", 8, SERVER)], 1000

        def five(parent):
            nonlocal pid
            pid += 5
            rows.extend([proc(pid, parent, "cmd.exe", 5, NPX), proc(pid + 1, pid, "conhost.exe", 5), proc(pid + 2, pid, "node.exe", 5, "node.exe npx-cli.js"),
                         proc(pid + 3, pid + 2, "cmd.exe", 5), proc(pid + 4, pid + 3, "node.exe", 5, "node.exe server.js")])
        for _ in range(67):
            five(210)
        spare = 671 - 495 - 22  # what the detached trees hold besides helpers, the brokers and Codex itself
        for tree in range(11):
            broker = 100_000 + tree * 2
            rows += [proc(broker, 9999, "node.exe", 6, BROKER), proc(broker + 1, broker, "codex.exe", 6, SERVER)]
            for _ in range(9):
                five(broker + 1)
            for i in range(spare // 11):
                rows.append(proc(200_000 + tree * 100 + i, broker + 1, "git.exe", 1))
        with database() as con:
            _, page = page_of(table(*rows), files=(), con=con)
        c = page["combined"]
        playwright = next(h for h in c["helpers"] if h["name"] == "@playwright/mcp")
        self.assertEqual((playwright["copies"], playwright["procs"], playwright["origins"]), (166, 830, {"desktop": 67, "unknown": 99}))
        self.assertEqual(c["copies"], 166)
        unknown = next(o for o in c["origins"] if o["origin"] == "unknown")
        self.assertEqual((unknown["procs"], unknown["copies"], len(unknown["rows"])), (671, 99, 11))
        self.assertEqual(unknown["procs"] + 67 * 5, 1006)
        self.assertEqual(c["procs"], 1006 + 2, "the app and its Codex")

    def test_memory_keeps_what_was_measured_apart_from_what_was_not(self):
        procs = table(proc(1000, 100, "a.exe", ws=40), proc(1001, 100, "b.exe", ws=10), proc(1002, 100, "c.exe", ws=99))
        f = R.figures([1000, 1001, 1002], procs, usage.Usage(), {1000: (20.0, False), 1001: (7.0, True)})
        self.assertEqual([f[k] for k in ("private", "private_estimated", "measured", "estimated", "procs", "ws")], [20, 7, 1, 1, 3, 149])
        self.assertEqual((f["cpu"], f["cpu_known"]), (None, 0), "no baseline is not a zero")

    def test_an_estimate_stays_marked_in_the_table_of_helpers(self):
        with database() as con:
            _, page = page_of(table(*PC), con=con, uss_of=lambda r: (1.0, r["pid"] in (222, 521)))
        self.assertEqual({r["kind"]: [(h["name"], h["uss"], h["uss_estimated"]) for h in r["helpers"] if h["package"]] for r in page["rows"] if r.get("helpers")},
                         {"codex": [("@playwright/mcp", 3, 1)], "session": [("@playwright/mcp", 3, 1)], "leftover": [("@playwright/mcp", 3, 0)]})

    def test_processor_use_and_activity_between_two_samples(self):
        """Quiet needs a counter from both ends. A new helper is not quiet, and unknown is not either."""
        born = proc(730, 210, "cmd.exe", start=NOW + 5 * SECOND, cmd='cmd.exe /c "npx -y fresh-mcp"')
        with database() as con:
            self.assertIsNone(page_of(table(*PC), con=con)[1]["combined"]["window_ms"])
            take(con, reading(table(*PC)), FILES)
            busy = [{**r, "cpu": 16 * SECOND // 10} if r["pid"] == 322 else r for r in PC]
            _, page = page_of(table(*busy, born), con=con, at_s=60)
        c = page["combined"]
        self.assertEqual((c["window_ms"], c["cpu_known"], c["procs"]), (60_000, 16, 16))
        got = {h["name"]: [h[s] for s in R.ACTIVITY] for h in c["helpers"]}
        self.assertEqual(got, {"@playwright/mcp": [1, 2, 0], "fresh-mcp": [0, 0, 1]})

    def test_a_worker_as_a_share_of_the_whole_pc(self):
        before, after = proc(210, 100, "codex.exe", cpu=0), proc(210, 100, "codex.exe", cpu=16 * SECOND // 10)
        r = reading(table(after), at_s=2)
        r.cpus = 8
        prev = usage.Previous(1, NOW, reading(table(before)).awake, r.boot, 0, 0, False, {210: (before["start"], 0)})
        use = usage.measure(r, prev, 5)
        self.assertAlmostEqual(use.cpu([210]), 10.0)
        self.assertEqual((use.activity([210]), use.activity([100]), use.activity([])), ("active", "unknown", "unknown"))
        lower = usage.measure(r, usage.Previous(1, NOW, prev.awake, r.boot, 0, 0, False, {210: (before["start"], 10 ** 12)}), 5)
        self.assertEqual(lower.activity([210]), "unknown", "a counter that fell says nothing")

    def test_copies_are_told_apart_as_in_the_row_of_codex(self):
        def plain(copies):
            return {name: {top: sorted(pids) for top, pids in of.items()} for name, of in copies.items()}
        nested = [proc(223, 222, "codex.exe", 6, "codex.exe exec"), *helper(230, 223, 5), proc(240, 210, "conhost.exe", 7), proc(241, 210, "", 7), proc(242, 223, "conhost.exe", 5)]
        for rows in (PC, [*PC, *nested]):
            procs, owned, found = look(*rows, files=FILES)
            for run in found.runtimes:
                tree = [p for p in run.pids if found.members[p].role != "wrapper"]
                mine = {}
                for p in tree:
                    m = found.members[p]
                    mine.setdefault(m.name, {}).setdefault(m.copy, []).append(p)
                self.assertEqual(plain(mine), plain(O.helpers(procs, tree)))
            codex = next(o for o in owned if o["kind"] == "codex")
            self.assertEqual(plain(found.helpers(procs, codex)), plain(O.helpers(procs, codex["pids"])))

    def test_what_a_launcher_is(self):
        procs = table(*helper(220, 100, 5), proc(230, 100, "pwsh.exe", 5, "pwsh.exe -c 1"), proc(240, 100, "node.exe", 5, '"C:\\n\\node.exe" "C:\\n\\node_modules\\npm\\bin\\npx-cli.js" -y a-mcp'),
                      proc(241, 240, "node.exe", 5, MCP))
        self.assertEqual(R.part_of(procs, [220, 221, 222]), {220: "launcher", 221: "launcher", 222: "server"})
        self.assertEqual(R.part_of(procs, [230]), {230: "server"}, "a shell with nothing below it does the work itself")
        self.assertEqual(R.part_of(procs, [240, 241]), {240: "launcher", 241: "server"})


if __name__ == "__main__":
    unittest.main()
