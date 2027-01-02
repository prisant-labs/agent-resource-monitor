; What the setup file and the uninstaller do beside Tauri's own steps. docs/safety-model.md says what they may do.
;
; The app knows how to move its recorder and its switches, see shell/src/setup.rs. Each hook only starts it, except the
; last one: by then the app is gone. Both copies use this file. ${BUNDLEID} and ${MAINBINARYNAME} are those of the copy.

Var HookQuiet   ; " --silent" when nobody can answer a question
Var HookMode    ; " --update" when a newer version follows at once
Var HookCode
Var HookHistory

; In the folder while files are missing or half copied. here.rs looks for it, so that the app does not turn on a recorder
; that cannot run.
!define HOOK_UNFINISHED "$INSTDIR\setup-not-finished"

; Hold this until the program ends. The app does not start while files are replaced, see is_under_way in setup.rs.
!macro HOOK_BEGIN
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\${BUNDLEID}.setup") p .s'
  Pop $HookCode
  StrCpy $HookQuiet ""
  ${If} ${Silent}
  ${OrIf} $PassiveMode = 1
    StrCpy $HookQuiet " --silent"
  ${EndIf}
!macroend

; Start the installed app for one of its commands. A program that does not start at all counts as 0, so that a broken
; copy can be replaced and removed.
!macro HOOK_RUN words
  StrCpy $HookCode 0
  ClearErrors
  ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" ${words}' $HookCode
  ${If} ${Errors}
    StrCpy $HookCode 0
  ${EndIf}
!macroend

; The three folders of the app. The first installation refuses a folder that has one of them already.
!macro HOOK_CLEAR
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\licenses"
  RMDir /r "$INSTDIR\app"
!macroend

; Stop before anything was changed, and say why.
!macro HOOK_REFUSE text
  ${If} $HookQuiet == ""
    MessageBox MB_OK|MB_ICONEXCLAMATION "${text}"
  ${EndIf}
  Abort "${text}"
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro HOOK_BEGIN
  ; A second folder would leave the first one behind, without an entry to uninstall it.
  ReadRegStr $HookHistory HKCU "${MANUPRODUCTKEY}" ""
  ${If} $HookHistory != ""
  ${AndIf} $HookHistory != $INSTDIR
  ${AndIf} ${FileExists} "$HookHistory\${MAINBINARYNAME}.exe"
    !insertmacro HOOK_REFUSE "${PRODUCTNAME} is installed in another folder: $HookHistory. Install it there, or uninstall it first."
  ${EndIf}
  ; The next version deletes these three folders, so they must not be somebody else's from the beginning.
  ${IfNot} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
  ${AndIfNot} ${FileExists} "$INSTDIR\app\install.json"
    ${If} ${FileExists} "$INSTDIR\python\*.*"
    ${OrIf} ${FileExists} "$INSTDIR\app\*.*"
    ${OrIf} ${FileExists} "$INSTDIR\licenses\*.*"
      !insertmacro HOOK_REFUSE "This folder already has a folder named python, app or licenses: $INSTDIR. Choose an empty one."
    ${EndIf}
  ${EndIf}
  ${If} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro HOOK_RUN "before-update$HookQuiet"
    ${If} $HookCode <> 0
      Abort "${PRODUCTNAME} is still running, so nothing was changed."
    ${EndIf}
  ${EndIf}
  ; What still has the name of the app runs from another folder, such as a build of its source. Tauri's next step would end
  ; it. Setup ends no program, so it stops here, while every file is still in place.
  nsis_tauri_utils::FindProcessCurrentUser "${MAINBINARYNAME}.exe"
  Pop $HookCode
  ${If} $HookCode = 0
    ${If} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
      !insertmacro HOOK_RUN "setup --silent"
    ${EndIf}
    !insertmacro HOOK_REFUSE "Another copy of ${PRODUCTNAME} is running. Choose Exit in the menu of its icon, and start setup again."
  ${EndIf}
  FileOpen $HookCode "${HOOK_UNFINISHED}" w
  FileClose $HookCode
  ; Files that the new version does not have would stay for ever. What is here is this app's own, see the check above.
  !insertmacro HOOK_CLEAR
!macroend

!macro NSIS_HOOK_POSTINSTALL
  Delete "${HOOK_UNFINISHED}"
  !insertmacro HOOK_RUN "setup$HookQuiet"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro HOOK_BEGIN
  StrCpy $HookMode ""
  ${If} $UpdateMode = 1
    StrCpy $HookMode " --update"
  ${EndIf}
  !insertmacro HOOK_RUN "before-uninstall$HookMode$HookQuiet"
  ${If} $HookCode = 3
    Abort "${PRODUCTNAME} was not uninstalled."
  ${EndIf}
  ; After any other error it goes on, so that a broken copy can be removed. Tauri's next step asks about a running app.
!macroend

!macro NSIS_HOOK_POSTUNINSTALL
  ; Tauri deletes file by file. One that another program held for a moment is still here, and the next setup would take
  ; its folder for somebody else's.
  !insertmacro HOOK_CLEAR
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    RMDir /r "$LOCALAPPDATA\${BUNDLEID}"  ; what the engine of the window kept
    Delete "${HOOK_UNFINISHED}"
    RMDir "$INSTDIR"
    DeleteRegKey HKCU "${MANUPRODUCTKEY}"  ; where it was installed. Tauri keeps it unless the box is ticked
    DeleteRegKey /ifempty HKCU "${MANUKEY}"

    ; The only place that deletes recorded history.
    StrCpy $HookHistory ""
    !if "${PRODUCTNAME}" == "Agent Resource Monitor Test"
      ReadEnvStr $HookHistory AGENT_RESOURCE_MONITOR_HOME
    !else
      ${If} $PROFILE != ""
        StrCpy $HookHistory "$PROFILE\.agent-resource-monitor"
      ${EndIf}
    !endif
    ClearErrors
    ${GetOptions} $CMDLINE "/HISTORY" $HookCode
    ${IfNot} ${Errors}
      StrCpy $DeleteAppDataCheckboxState 1
    ${EndIf}
    ${If} $HookHistory != ""
      ${If} $DeleteAppDataCheckboxState = 1
        RMDir /r "$HookHistory"
        ${If} $HookQuiet == ""
        ${AndIf} ${FileExists} "$HookHistory\*.*"
          MessageBox MB_OK|MB_ICONEXCLAMATION "Not all of your recorded history could be deleted, because another program uses it. The rest is in this folder:$\n$\n$HookHistory"
        ${EndIf}
      ${ElseIf} $HookQuiet == ""
      ${AndIf} ${FileExists} "$HookHistory\*.*"
        MessageBox MB_OK|MB_ICONINFORMATION "Your recorded history was kept. It is in this folder:$\n$\n$HookHistory$\n$\nA new installation goes on with it."
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend
