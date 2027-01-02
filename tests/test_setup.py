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
        changes = [i for i, line in enumerate(lines) if line.startswith(("RMDir", "Delete", "File", "!insertmacro HOOK_CLEAR"))]
        refusals = [i for i, line in enumerate(lines) if line.startswith(("Abort", "!insertmacro HOOK_REFUSE"))]
        self.assertEqual(len(refusals), 4)
        self.assertLess(max(refusals), min(changes), "it stops before the first change")
        self.assertRegex(" ".join(macro("HOOK_REFUSE")), r'^\$\{If\} \$HookQuiet == "" MessageBox .* \$\{EndIf\} Abort ')

    def test_setup_ends_no_program_of_its_name(self):
        lines = macro("NSIS_HOOK_PREINSTALL")
        looks = lines.index('nsis_tauri_utils::FindProcessCurrentUser "${MAINBINARYNAME}.exe"')
        self.assertEqual(lines[looks + 1:looks + 5], ["Pop $HookCode", "${If} $HookCode = 0", '${If} ${FileExists} "$INSTDIR\\${MAINBINARYNAME}.exe"',
                                                      '!insertmacro HOOK_RUN "setup --silent"'], "the switches go back before it stops")
        self.assertNotIn("KillProcess", (SHELL / "windows" / "hooks.nsh").read_text("utf-8"))

    def test_an_unfinished_setup_leaves_a_mark(self):
        text = (SHELL / "windows" / "hooks.nsh").read_text("utf-8")
        name, = re.findall(r'!define HOOK_UNFINISHED "\$INSTDIR\\(.+)"', text)
        self.assertIn('join("%s")' % name, (SHELL / "src" / "here.rs").read_text("utf-8"))
        before = macro("NSIS_HOOK_PREINSTALL")
        self.assertLess(before.index('FileOpen $HookCode "${HOOK_UNFINISHED}" w'), before.index("!insertmacro HOOK_CLEAR"))
        self.assertEqual(macro("NSIS_HOOK_POSTINSTALL")[0], 'Delete "${HOOK_UNFINISHED}"')

    def test_an_uninstaller_goes_on_unless_a_person_called_it_off(self):
        lines = macro("NSIS_HOOK_PREUNINSTALL")
        self.assertEqual([lines[i - 1] for i, line in enumerate(lines) if line.startswith("Abort")], ["${If} $HookCode = 3"])

    def test_an_update_keeps_the_switches_and_the_data(self):
        lines = macro("NSIS_HOOK_PREUNINSTALL")
        self.assertEqual(lines[lines.index("${If} $UpdateMode = 1") + 1], 'StrCpy $HookMode " --update"')
        lines = macro("NSIS_HOOK_POSTUNINSTALL")
        self.assertEqual(lines.pop(0), "!insertmacro HOOK_CLEAR", "or a remnant stops the next setup")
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
        ticked = [i for i, line in enumerate(lines) if line.startswith("StrCpy $DeleteAppDataCheckboxState")]
        self.assertEqual(len(ticked), 1)
        self.assertEqual(lines[ticked[0] - 3:ticked[0]], ["ClearErrors", '${GetOptions} $CMDLINE "/HISTORY" $HookCode', "${IfNot} ${Errors}"])

    def test_a_person_is_told_where_the_history_is(self):
        lines = macro("NSIS_HOOK_POSTUNINSTALL")
        rest, said = [i for i, line in enumerate(lines) if line.startswith("MessageBox")]
        self.assertEqual(lines[rest - 3:rest], ['RMDir /r "$HookHistory"', '${If} $HookQuiet == ""', '${AndIf} ${FileExists} "$HookHistory\\*.*"'])
        self.assertIn("$HookHistory", lines[said])
        self.assertEqual(lines[said - 2:said], ['${ElseIf} $HookQuiet == ""', '${AndIf} ${FileExists} "$HookHistory\\*.*"'])

    def test_only_folders_of_this_app_are_removed(self):
        removed = [line for name in ("HOOK_CLEAR", *("NSIS_HOOK_" + hook for hook in self.hooks)) for line in macro(name) if line.startswith("RMDir /r")]
        self.assertEqual(removed, ['RMDir /r "$INSTDIR\\%s"' % part for part in ("python", "licenses", "app")]
                         + ['RMDir /r "$LOCALAPPDATA\\${BUNDLEID}"', 'RMDir /r "$HookHistory"'])
        # Folders of these names that are not this app's stop the first installation.
        text = " ".join(macro("NSIS_HOOK_PREINSTALL"))
        self.assertIn('${IfNot} ${FileExists} "$INSTDIR\\${MAINBINARYNAME}.exe" ${AndIfNot} ${FileExists} "$INSTDIR\\app\\install.json" '
                      '${If} ${FileExists} "$INSTDIR\\python\\*.*" ${OrIf} ${FileExists} "$INSTDIR\\app\\*.*" ${OrIf} ${FileExists} "$INSTDIR\\licenses\\*.*" '
                      '!insertmacro HOOK_REFUSE', text)

    def test_one_folder_at_a_time(self):
        text = " ".join(macro("NSIS_HOOK_PREINSTALL"))
        self.assertIn('ReadRegStr $HookHistory HKCU "${MANUPRODUCTKEY}" "" ${If} $HookHistory != "" ${AndIf} $HookHistory != $INSTDIR '
                      '${AndIf} ${FileExists} "$HookHistory\\${MAINBINARYNAME}.exe" !insertmacro HOOK_REFUSE', text)


if __name__ == "__main__":
    unittest.main()
