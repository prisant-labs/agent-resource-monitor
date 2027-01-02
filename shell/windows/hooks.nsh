; What the setup file and the uninstaller do beside Tauri's own steps. docs/safety-model.md says what they may do.
;
; The app knows how to move its recorder and its switches, see shell/src/setup.rs. Each hook only starts it, except the
; last one: by then the app is gone. Both copies use this file. ${BUNDLEID} and ${MAINBINARYNAME} are those of the copy.

Var HookQuiet   ; " --silent" when nobody can answer a question
Var HookMode    ; " --update" when a newer version follows at once
Var HookCode
Var HookHistory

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

!macro NSIS_HOOK_PREINSTALL
  !insertmacro HOOK_BEGIN
  ${If} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro HOOK_RUN "before-update$HookQuiet"
    ${If} $HookCode <> 0
      Abort "${PRODUCTNAME} is still running, so nothing was changed."
    ${EndIf}
  ${EndIf}
  ; Files that the new version does not have would stay for ever. Only this app writes install.json, so the folder
  ; beside it is not the Python of somebody else.
  ${If} ${FileExists} "$INSTDIR\app\install.json"
    RMDir /r "$INSTDIR\python"
    RMDir /r "$INSTDIR\licenses"
    RMDir /r "$INSTDIR\app"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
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
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    RMDir /r "$LOCALAPPDATA\${BUNDLEID}"  ; what the engine of the window kept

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
      ${ElseIf} $HookQuiet == ""
      ${AndIf} ${FileExists} "$HookHistory\*.*"
        MessageBox MB_OK|MB_ICONINFORMATION "Your recorded history was kept. It is in this folder:$\n$\n$HookHistory$\n$\nA new installation goes on with it."
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend
