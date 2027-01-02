"""The setup file of the Windows app, as its configuration and its hooks say. Nothing is built or installed here.

tests/check_installed.py installs the test copy, and runs on GitHub's PC only.
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHELL = ROOT / "shell"


def macro(name):
    """The lines of one hook, without comments."""
    text = (SHELL / "windows" / "hooks.nsh").read_text("utf-8")
    body, = re.findall(r"^!macro %s\b[^\n]*\n(.*?)^!macroend" % name, text, re.S | re.M)
    return [line for line in (re.sub(r"(^|\s);.*", "", line).strip() for line in body.splitlines()) if line]


class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = json.loads((SHELL / "tauri.setup.conf.json").read_text("utf-8"))["bundle"]
        cls.nsis = cls.bundle["windows"]["nsis"]

    def test_it_never_downloads_the_engine(self):
        self.assertEqual(self.bundle["windows"]["webviewInstallMode"], {"type": "skip"})

    def test_it_installs_for_one_user_without_administrator_rights(self):
        self.assertEqual((self.bundle["targets"], self.nsis["installMode"]), (["nsis"], "currentUser"))

    def test_it_brings_the_folder_of_the_bundle_and_nothing_else(self):
        self.assertEqual(self.bundle["resources"], {"../build/setup/%s/" % part: part + "/" for part in ("python", "app", "licenses")})
        self.assertIn("'build\\setup'", (ROOT / "scripts" / "build-app.ps1").read_text("utf-8"))

    def test_the_box_says_that_history_cannot_be_recreated(self):
        words = (SHELL / self.nsis["customLanguageFiles"]["English"]).read_text("utf-8")
        text, = re.findall(r'LangString deleteAppData \$\{LANG_ENGLISH\} "(.+)"', words)
        self.assertIn("recorded history", text)
        self.assertIn("cannot be recreated", text)
        self.assertNotIn("{{", words, "Tauri fills these in only in its own language files")

    def test_the_tools_that_build_it_are_pinned(self):
        given = json.loads((SHELL / "setup-tools" / "package.json").read_text("utf-8"))
        locked = json.loads((SHELL / "setup-tools" / "package-lock.json").read_text("utf-8"))["packages"]
        version = given["devDependencies"]["@tauri-apps/cli"]
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(locked["node_modules/@tauri-apps/cli"]["version"], version)
        for name, part in locked.items():
            if name:
                self.assertRegex(part["integrity"], "^sha512-", name)


class Hooks(unittest.TestCase):
    hooks = ("PREINSTALL", "POSTINSTALL", "PREUNINSTALL", "POSTUNINSTALL")

    def test_every_hook_of_tauri_is_there(self):
        for name in self.hooks:
            self.assertTrue(macro("NSIS_HOOK_" + name), name)

    def test_the_app_is_told_when_nobody_can_answer(self):
        begin = " ".join(macro("HOOK_BEGIN"))
        self.assertRegex(begin, r'\$\{If\} \$\{Silent\} \$\{OrIf\} \$PassiveMode = 1 StrCpy \$HookQuiet " --silent"')
        for name, command in (("PREINSTALL", "before-update$HookQuiet"), ("POSTINSTALL", "setup$HookQuiet"),
                              ("PREUNINSTALL", "before-uninstall$HookMode$HookQuiet")):
            self.assertIn('!insertmacro HOOK_RUN "%s"' % command, macro("NSIS_HOOK_" + name))
        for name in ("PREINSTALL", "PREUNINSTALL"):
            self.assertEqual(macro("NSIS_HOOK_" + name)[0], "!insertmacro HOOK_BEGIN", "before anything else")

    def test_setup_stops_when_the_app_still_runs(self):
        lines = macro("NSIS_HOOK_PREINSTALL")
        asked = lines.index('!insertmacro HOOK_RUN "before-update$HookQuiet"')
        self.assertEqual(lines[asked + 1], "${If} $HookCode <> 0")
        self.assertRegex(lines[asked + 2], "^Abort ")
        self.assertLess(asked, min(i for i, line in enumerate(lines) if line.startswith("RMDir")), "no file goes before that")

    def test_an_uninstaller_goes_on_unless_a_person_called_it_off(self):
        lines = macro("NSIS_HOOK_PREUNINSTALL")
        self.assertEqual([lines[i - 1] for i, line in enumerate(lines) if line.startswith("Abort")], ["${If} $HookCode = 3"])

    def test_an_update_keeps_the_switches_and_the_data(self):
        lines = macro("NSIS_HOOK_PREUNINSTALL")
        self.assertEqual(lines[lines.index("${If} $UpdateMode = 1") + 1], 'StrCpy $HookMode " --update"')
        lines = macro("NSIS_HOOK_POSTUNINSTALL")
        self.assertEqual((lines[0], lines[-1]), ("${If} $UpdateMode <> 1", "${EndIf}"))
        depth = 0
        for i, line in enumerate(lines):
            depth += line.startswith("${If")
            self.assertGreater(depth, 0, "%s is not inside of it" % line)
            depth -= line == "${EndIf}"
            self.assertEqual(depth == 0, i == len(lines) - 1)

    def test_the_history_goes_only_with_the_box_or_the_switch(self):
        text = (SHELL / "windows" / "hooks.nsh").read_text("utf-8")
        self.assertEqual(text.count(".agent-resource-monitor\""), 1, "the folder is named in one place only")
        lines = macro("NSIS_HOOK_POSTUNINSTALL")
        deletes = [i for i, line in enumerate(lines) if "HookHistory" in line and line.startswith(("RMDir", "Delete"))]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(lines[deletes[0] - 2:deletes[0] + 1], ['${If} $HookHistory != ""', "${If} $DeleteAppDataCheckboxState = 1", 'RMDir /r "$HookHistory"'])
        for name in ("PREINSTALL", "POSTINSTALL", "PREUNINSTALL"):
            self.assertNotIn("HookHistory", " ".join(macro("NSIS_HOOK_" + name)))
        ticked = [i for i, line in enumerate(lines) if line.startswith("StrCpy $DeleteAppDataCheckboxState")]
        self.assertEqual(len(ticked), 1)
        self.assertEqual(lines[ticked[0] - 3:ticked[0]], ["ClearErrors", '${GetOptions} $CMDLINE "/HISTORY" $HookCode', "${IfNot} ${Errors}"])

    def test_a_person_is_told_where_the_history_is(self):
        lines = macro("NSIS_HOOK_POSTUNINSTALL")
        said, = [i for i, line in enumerate(lines) if line.startswith("MessageBox")]
        self.assertIn("$HookHistory", lines[said])
        self.assertEqual(lines[said - 2:said], ['${ElseIf} $HookQuiet == ""', '${AndIf} ${FileExists} "$HookHistory\\*.*"'])

    def test_only_folders_of_this_app_are_removed(self):
        removed = [line for name in self.hooks for line in macro("NSIS_HOOK_" + name) if line.startswith(("RMDir", "Delete"))]
        self.assertEqual(removed, ['RMDir /r "$INSTDIR\\python"', 'RMDir /r "$INSTDIR\\licenses"', 'RMDir /r "$INSTDIR\\app"',
                                   'RMDir /r "$LOCALAPPDATA\\${BUNDLEID}"', 'RMDir /r "$HookHistory"'])
        lines = macro("NSIS_HOOK_PREINSTALL")
        self.assertEqual(lines[lines.index(removed[0]) - 1], '${If} ${FileExists} "$INSTDIR\\app\\install.json"')


if __name__ == "__main__":
    unittest.main()
