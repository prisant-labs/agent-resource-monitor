# The Windows app: install, update, uninstall, go back

The app brings everything in one setup file: a tray icon, a window with the page, the recorder, and a Python of its own. It comes with version 0.9.0, which is not released yet. Until then, run the tool from its folder, as the [README](../README.md) says.

You need Windows 11. The window is drawn by WebView2, which is part of Windows 11. Without it, the page opens in your default browser.

## Install

1. If you use the tray program from the project folder, choose **Exit** in its menu.
2. Start the setup file. It needs no administrator rights and no internet.
3. The file is not signed, so Windows may warn about an unknown publisher. Choose **More info** and then **Run anyway**, if you have the file from this project's page on GitHub.
4. Setup copies the files to `%LOCALAPPDATA%\Agent Resource Monitor`, or to another folder that you choose. It refuses a folder that already has one named `python`, `app` or `licenses`. Then it asks what applies to your PC:

| Question | With a yes | With a no |
|---|---|---|
| Record a history? It comes when nothing records yet | A scheduled task takes a sample every few minutes | Nothing is recorded. **Record history** in the menu turns it on later |
| Move the recorder? It comes when another copy of this tool records | The task runs the installed copy from now on. The old task is saved as a file | The other copy goes on recording |
| Start with Windows? | The icon appears when you sign in | Start the app from the Start menu |
| Remove the old shortcut? It comes when the older tray program starts with Windows | Only the app starts with Windows | Both start |

The history stays in its folder, `.agent-resource-monitor` in your user folder. The app and a copy in a project folder use the same one.

A click on the tray icon opens the window. To see what a memory warning looks like, open PowerShell and run:

```powershell
& "$env:LOCALAPPDATA\Agent Resource Monitor\python\python.exe" -m agent_resource_monitor test-warning
```

## Update

Start the newer setup file. The app closes by itself, and it finishes a stop that is under way first. Setup offers two ways, and both keep the history, the size of the window and the two switches:

- **Uninstall before installing** is chosen at first. The older copy then shows its own window with a box that deletes the recorded history. **Leave that box empty.** It deletes the history for good on this way too.
- **Do not uninstall** replaces the files.

Nothing is recorded while files are replaced. Finish the windows of setup without a long break, because the gap stays in the history. If setup was interrupted, start it again. It puts the switches back for one hour. After that it says that recording is off, and you turn on **Record history** in the menu yourself.

A newer version goes into the same folder as the older one. To move the app to another folder, uninstall it first.

The app does not look for new versions. Its menu and **About** show the version that you have.

## Uninstall

Open **Settings** of Windows, then **Apps** and **Installed apps**, and uninstall Agent Resource Monitor there. This removes the app, its entries in Windows, the data of its window, and the recorder's task if the installed copy runs it.

**The history stays,** and the last window names its folder. To delete it too, tick the box for it. It cannot be recreated. Exit the older tray program first if it runs, and close its page, because Windows keeps files that a program uses. The last window says so if something is left.

If uninstalling was interrupted, for example by a restart, some files can stay, and setup then refuses that folder. Delete `%LOCALAPPDATA%\Agent Resource Monitor` by hand. The history is not in it.

Without a window, for example in a script, the history stays as well. Only the switch `/HISTORY` deletes it:

```powershell
& "$env:LOCALAPPDATA\Agent Resource Monitor\uninstall.exe" /S
```

## Go back to the project folder

The history keeps its form, so the tool in the project folder can go on with it.

1. Uninstall the app, and leave the box for the history empty.
2. Open PowerShell in the project folder, and register the recorder again:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register-task.ps1
```

3. Start the tray program from the project folder again, if you used it. Its menu has **Start with Windows**.

To get back exactly the task that setup replaced, use the file that it saved instead of step 2. Its name begins with `recorder-task-before-`, and it is in the history folder. This takes the newest one:

```powershell
$saved = Get-ChildItem "$HOME\.agent-resource-monitor\recorder-task-before-*.xml" | Sort-Object LastWriteTime | Select-Object -Last 1
Register-ScheduledTask -TaskName AgentResourceMonitor-Collector -Force -Xml (Get-Content -Raw -LiteralPath $saved.FullName)
```

You can also keep the app and only give the recorder back to the project folder. Add `-TakeOver` to the command of step 2, because the script does not replace the task of an installed copy without it.
