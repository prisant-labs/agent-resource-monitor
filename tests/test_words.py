"""The lists of every kind, risk, limit, event and status have to be complete.

tests/test_demo.py asks for an example of each word on these lists. So a word that the code uses and
no list names would slip past it. This reads the code itself.
"""

import ast
import re
import unittest
from pathlib import Path

from agent_resource_monitor import capture, codex_jobs, origins, owners, places, sessions, stop, store

CODE = Path(owners.__file__).parent


def tree(name):
    return ast.parse((CODE / name).read_text(encoding="utf-8"))


def function(name, of):
    return next(n for n in ast.walk(tree(name)) if isinstance(n, ast.FunctionDef) and n.name == of)


def words(node):
    """Every text that this part of the code can give, also through `a if b else c`. Something worked out gives None."""
    if isinstance(node, ast.Constant):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return words(node.body) + words(node.orelse)
    return [None]


def calls(node, called, position):
    """The texts given at one position to every call of a function."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) == called and len(n.args) > position:
            out += words(n.args[position])
    return out


def everywhere(called, position):
    return [w for f in CODE.glob("*.py") for w in calls(tree(f.name), called, position)]


class Lists(unittest.TestCase):
    def same(self, found, listed, what):
        self.assertTrue(found, "nothing found, so this test no longer reads the right code")
        self.assertNotIn(None, found, "%s is worked out by the code, so nothing can check it. Write the word itself" % what)
        self.assertEqual(sorted(set(found)), sorted(listed), "%s: the code and the list differ" % what)

    def test_kinds_of_rows(self):
        found = calls(function("owners.py", "assign"), "claim", 0)
        for node in ast.walk(function("collector.py", "fold_small")):
            if isinstance(node, ast.Dict):
                found += [w for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant) and k.value == "kind" for w in words(v)]
        self.same(found, owners.KINDS, "owners.KINDS")

    def test_kinds_of_leftovers(self):
        found = [w for n in ast.walk(function("owners.py", "leftover_kind")) if isinstance(n, ast.Return) for w in words(n.value)]
        self.same([w for w in found if w is not None], owners.LEFTOVER_KINDS, "owners.LEFTOVER_KINDS")
        self.assertTrue(all(isinstance(n.value, (ast.Constant, ast.IfExp)) for n in ast.walk(function("owners.py", "leftover_kind"))
                            if isinstance(n, ast.Return)), "a kind is worked out by the code, so nothing can check it")

    def test_risks(self):
        self.same(calls(function("stop.py", "risks"), "add", 0), stop.RISKS, "stop.RISKS")

    def test_limits(self):
        node, used = function("stop.py", "problems"), []
        for n in ast.walk(node):
            if isinstance(n, ast.Subscript) and getattr(n.value, "id", "") == "LIMITS":
                used += words(n.slice)
        self.same(used, stop.LIMITS, "stop.LIMITS")
        texts = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value != ast.get_docstring(node, clean=False)]
        self.assertEqual([t for t in texts if t.endswith(".")], [], "a limit belongs into stop.LIMITS")

    def test_events_and_activities(self):
        self.same(everywhere("add_event", 2), store.EVENTS, "store.EVENTS")
        found = [w for f in CODE.glob("*.py") for w in re.findall(r"INSERT INTO activity .*?VALUES \(\?, '([\w-]+)'",
                 re.sub(r'"\s*\n\s*"', "", (CODE / f.name).read_text(encoding="utf-8")), re.S)]
        self.same(found, store.ACTIVITIES, "store.ACTIVITIES")

    def test_outcomes_of_a_stop(self):
        run = function("stop.py", "run")
        found = calls(run, "note", 0) + calls(run, "settle", 1) + calls(tree("screen.py"), "log", 2)
        for n in ast.walk(run):
            if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "outcome":
                found += words(n.value)
        self.same([w for w in found if w is not None], stop.OUTCOMES, "stop.OUTCOMES")

    def test_the_readme_names_every_setting(self):
        text = (CODE.parent / "README.md").read_text(encoding="utf-8")
        for key, (default, low, high) in store.NUMBER_SETTINGS.items():
            self.assertRegex(text, r"\| `%s` \| %d \| %d to %d \|" % (key, default, low, high))
        self.assertIn("| `never_stop` |", text)

    def test_why_something_is_not_opened(self):
        found = [w for n in ast.walk(tree("places.py")) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "refused" for w in words(n.args[0])]
        self.same(found, places.WHY, "places.WHY")

    def test_statuses_of_a_session(self):
        found = []
        for name in ("stop.py", "screen.py"):
            for n in ast.walk(tree(name)):
                if isinstance(n, ast.Compare) and "status" in ast.unparse(n.left):
                    for side in n.comparators:
                        found += [c.value for c in getattr(side, "elts", [side]) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        self.same(found, sessions.STATUSES, "sessions.STATUSES")

    def test_what_started_codex_and_what_a_process_is_in_it(self):
        launch, find = function("origins.py", "_launch"), function("origins.py", "find")
        found = [w for n in ast.walk(launch) if isinstance(n, ast.Return) for w in words(n.value.elts[0])]
        self.same(found, origins.ORIGINS, "origins.ORIGINS")
        self.same(calls(find, "Member", 1), origins.ROLES, "origins.ROLES")
        parts = [w for n in ast.walk(function("origins.py", "part_of")) if isinstance(n, ast.DictComp) for w in words(n.value) if w]
        self.same(parts, origins.PARTS, "origins.PARTS")
        found = [w for n in ast.walk(function("usage.py", "activity")) if isinstance(n, ast.Return) for w in words(n.value)]
        self.same(found, origins.ACTIVITY, "origins.ACTIVITY")
        text = (CODE / "web" / "combined.js").read_text(encoding="utf-8")
        for start, listed in (("ORIGIN", origins.ORIGINS), ("ROLE", origins.ROLES)):
            self.assertLessEqual(set(listed), set(re.findall(r"(\w+): [\[\"]", re.search(r"const %s = \{(.*?)\};" % start, text, re.S)[1])))
        for word in origins.ACTIVITY:
            self.assertIn("h." + word, text)

    def test_jobs_of_the_codex_plugin(self):
        read = function("codex_jobs.py", "read")
        found = [w for n in ast.walk(read) if isinstance(n, ast.Dict) for k, v in zip(n.keys, n.values) if getattr(k, "value", "") == "found" for w in words(v)]
        found += [w for n in ast.walk(read) if isinstance(n, ast.Assign) and "found" in ast.unparse(n.targets[0]) and isinstance(n.value, ast.Constant) for w in words(n.value)]
        self.same(found, codex_jobs.FOUND, "codex_jobs.FOUND")
        text = (CODE / "web" / "combined.js").read_text(encoding="utf-8")
        for start, listed in (("JOB", (*codex_jobs.STATUSES, "unknown")), ("FITS", codex_jobs.FOUND)):
            self.assertEqual(set(re.findall(r'"?([\w-]+)"?: "', re.search(r"const %s = \{(.*?)\};" % start, text, re.S)[1])), set(listed))

    def test_the_short_recording(self):
        code = tree("capture.py")
        found = [w for n in ast.walk(code) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) in ("state", "self.state") for w in words(n.value) if w]
        found += [w for n in ast.walk(code) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]).startswith(("(self.state", "(self.count")) for w in words(n.value.elts[0 if "count" not in ast.unparse(n.targets[0]) else 1]) if w]
        self.assertEqual({w for w in found + calls(code, "_end", 0) if isinstance(w, str)}, set(capture.STATES))
        line = next(n.value for n in ast.walk(function("capture.py", "step")) if isinstance(n, ast.Return))
        self.assertEqual({k.value for k in line.keys} - {"at_ms", "s", "late", "took_ms"}, set(capture.FIGURES))
        text = (CODE / "web" / "record.js").read_text(encoding="utf-8")
        for start, listed in (("FIGURE", capture.FIGURES), ("RECORDED", capture.STATES), ("HINT", capture.HINTS)):
            self.assertEqual(set(re.findall(r"(\w+): [\[\"]", re.search(r"const %s = \{(.*?)\n?\};" % start, text, re.S)[1])), set(listed))

    def test_the_page_has_words_for_each(self):
        page = "\n".join((CODE / "web" / name).read_text(encoding="utf-8") for name in ("page.js", "list.js", "history.js"))

        def names(start):
            return set(re.findall(r'"?([\w-][\w -]*?)"?: ["\[]', re.search(r"const %s = \{(.*?)\n?  ?\};|const %s = \{(.*?)\};" % (start, start), page, re.S).group(0)))
        self.assertLessEqual(set(store.EVENTS) | set(store.ACTIVITIES) - {"stop"}, names("EVENT"))
        self.assertLessEqual(set(stop.OUTCOMES), names("OUTCOME"))
        self.assertLessEqual(set(owners.LEFTOVER_KINDS), names("KIND"))
        self.assertLessEqual(set(sessions.STATUSES), names("STATUS"))
        self.assertLessEqual(set(owners.KINDS) - {"small", "monitor"} | {"process"}, names("TARGET"))
        self.assertLessEqual(set(owners.KINDS) - {"browser", "scripted-browser"}, names("RAN_IN"))
        self.assertEqual(re.findall(r"^  (\w+): \[", re.search(r"^const SIGNS = \{\n(.*?)^\};", page, re.S | re.M)[1], re.M), list(owners.APPS))

    def test_a_process_that_has_not_exited_is_not_counted_as_ended(self):
        """stop.py counts it among those that it ended, and says so in these words, which the page looks for."""
        said = re.search(r'const NOT_YET = "(.*?)"', (CODE / "web" / "page.js").read_text(encoding="utf-8"))[1]
        self.assertIn('failed.append("%s' + said + '"', (CODE / "stop.py").read_text(encoding="utf-8"))

    def test_the_themes_and_the_colours_of_each_app(self):
        html, css = ((CODE / "web" / name).read_text(encoding="utf-8") for name in ("page.html", "page.css"))
        part = re.search(r'<select id="theme">.*?</select>', html, re.S)[0]
        self.assertEqual(re.findall(r'value="(\w+)"', part), list(store.VIEW["theme"]))
        self.assertEqual(re.findall(r'data-tab="(\w+)"', html), list(store.VIEW["tab"]))
        self.assertEqual({"windows", *re.findall(r'data-theme="(\w+)"', css)}, set(store.VIEW["theme"]))
        for app in owners.APPS:
            for start in ("g", "f", "k", "of"):
                self.assertRegex(css, r"\.%s-%s \{" % (start, app))
        used, named = set(re.findall(r"var\((--[\w-]+)", css)), set(re.findall(r"(--[\w-]+):", css))
        self.assertEqual(used, named, "a colour without a use, or one that is not there")


if __name__ == "__main__":
    unittest.main()
