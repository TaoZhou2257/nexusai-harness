; -- NexusAIHarness: directory-swap install/update/uninstall -----------------
;
; electron-builder's stock NSIS update path runs the *previous* uninstaller
; with `--updated`, which renames every installed file into
; %TEMP%\nsXXXX.tmp\old-install before removing the old directory. Our bundled
; profile contains paths close to (and with some usernames past) MAX_PATH, and
; NSIS's Rename cannot address those. One failed rename aborts the old
; uninstaller, and the new installer reports "Failed to uninstall old
; application files" - the field failure that forced users to uninstall first.
;
; This include replaces that path with the scheme DSH's own desktop package
; uses:
;   * a same-directory update never runs the old uninstaller at all;
;   * the new application is extracted into `<INSTDIR>.new-<guid>`;
;   * the old directory is renamed to `<INSTDIR>.old-<guid>`, the new one is
;     promoted to `<INSTDIR>`, and the old one is deleted with the `\\?\`
;     long-path prefix;
;   * a failure rolls the old directory back instead of half-deleting it.
;
; The installer still reuses electron-builder's registration, shortcuts,
; uninstaller and UI; only the payload swap is replaced.
!include "LogicLib.nsh"
!include "FileFunc.nsh"

Var DshPowerShellPath
Var DshCmdPath
Var DshProcessRunning
Var DshProcessMethod
Var DshProcessAttempt

; Locate processes whose executable lives under $INSTDIR. Electron's renderer,
; GPU, utility and bundled-node children all run from that tree, so a path
; prefix covers the whole application, not just the main process. The
; @(...) wrapper is required: with exactly one match, PowerShell 5.1's
; `.Count` is empty and the stock electron-builder check wrongly reports the
; application as not running.
!macro dshDetectRunning
  StrCpy $DshProcessMethod "powershell"
  System::Call 'kernel32::SetEnvironmentVariableW(w "NEXUSAI_INSTALL_DIR", w "$INSTDIR") i'
  nsExec::ExecToStack `"$DshPowerShellPath" -NoLogo -NoProfile -NonInteractive -Command "$$dir = $$env:NEXUSAI_INSTALL_DIR; if ($$null -eq $$dir) { exit 2 }; $$prefix = $$dir.TrimEnd('\') + '\'; if (@(Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 5 | Where-Object { $$_.ExecutablePath -and $$_.ExecutablePath.StartsWith($$prefix, [System.StringComparison]::OrdinalIgnoreCase) }).Count -gt 0) { exit 0 } else { exit 1 }"`
  Pop $R1
  Pop $R2
  ${If} $R1 == "0"
    StrCpy $DshProcessRunning "0"
  ${ElseIf} $R1 == "1"
    StrCpy $DshProcessRunning "1"
  ${Else}
    ; PowerShell blocked by policy: fall back to the image name. This cannot
    ; distinguish two installs of the same brand, but only runs when the exact
    ; check is unavailable.
    StrCpy $DshProcessMethod "tasklist"
    nsExec::ExecToStack `"$DshCmdPath" /C tasklist /FI "IMAGENAME eq ${APP_EXECUTABLE_FILENAME}" /FO CSV /NH | "$SYSDIR\findstr.exe" /B /I /C:"\"${APP_EXECUTABLE_FILENAME}\""`
    Pop $R1
    Pop $R2
    ${If} $R1 == "0"
      StrCpy $DshProcessRunning "0"
    ${Else}
      StrCpy $DshProcessRunning "1"
    ${EndIf}
  ${EndIf}
!macroend

!macro dshStopRunning
  DetailPrint "$(appClosing)"
  System::Call 'kernel32::SetEnvironmentVariableW(w "NEXUSAI_INSTALL_DIR", w "$INSTDIR") i'
  ${If} $DshProcessMethod == "powershell"
    nsExec::ExecToLog `"$DshPowerShellPath" -NoLogo -NoProfile -NonInteractive -Command "$$dir = $$env:NEXUSAI_INSTALL_DIR; $$prefix = $$dir.TrimEnd('\') + '\'; Get-CimInstance -ClassName Win32_Process -OperationTimeoutSec 5 | Where-Object { $$_.ExecutablePath -and $$_.ExecutablePath.StartsWith($$prefix, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }"`
  ${Else}
    nsExec::ExecToLog `"$SYSDIR\taskkill.exe" /F /T /IM "${APP_EXECUTABLE_FILENAME}"`
  ${EndIf}
  Sleep 500
!macroend

; The body expands inside DshCheckAppRunning / un.DshCheckAppRunning, which
; customHeader defines after electron-builder has defined APP_EXECUTABLE_FILENAME.
!macro dshCheckAppRunningBody
  StrCpy $DshPowerShellPath "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  StrCpy $DshCmdPath "$SYSDIR\cmd.exe"
  !insertmacro dshDetectRunning
  ${If} $DshProcessRunning == "0"
    ${If} ${isUpdated}
      ; An update may have been started while the app was shutting down.
      Sleep 1000
      !insertmacro dshDetectRunning
    ${ElseIfNot} ${Silent}
      MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION "$(appRunning)" /SD IDOK IDOK dshCloseRunning
      SetErrorLevel 2
      Quit
      dshCloseRunning:
    ${EndIf}

    !insertmacro dshDetectRunning
    ${If} $DshProcessRunning == "0"
      StrCpy $DshProcessAttempt "0"
      ${Do}
        !insertmacro dshStopRunning
        !insertmacro dshDetectRunning
        ${If} $DshProcessRunning != "0"
          ${ExitDo}
        ${EndIf}
        IntOp $DshProcessAttempt $DshProcessAttempt + 1
        ${If} $DshProcessAttempt >= 4
          ${ExitDo}
        ${EndIf}
      ${Loop}
      ${If} $DshProcessRunning == "0"
        MessageBox MB_OK|MB_ICONEXCLAMATION "$(appCannotBeClosed)" /SD IDOK
        SetErrorLevel 2
        Quit
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

!ifdef BUILD_UNINSTALLER
  !macro customCheckAppRunning
    Call un.DshCheckAppRunning
  !macroend
!else
  !macro customCheckAppRunning
    Call DshCheckAppRunning
  !macroend
!endif

!macro customHeader
  !ifdef BUILD_UNINSTALLER
    Function un.DshCheckAppRunning
      !insertmacro dshCheckAppRunningBody
    FunctionEnd
  !else
    Function DshCheckAppRunning
      !insertmacro dshCheckAppRunningBody
    FunctionEnd
  !endif
!macroend

!ifndef BUILD_UNINSTALLER
  !include "${__FILEDIR__}\installer-directories.nsh"

  ; Delete the renamed old directory after registration and shortcuts exist.
  !macro customInstall
    !insertmacro dshFinishDirectories
  !macroend
!endif
