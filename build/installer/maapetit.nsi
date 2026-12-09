Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

Name "MaaPetit"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\Programs\MaaPetit"
InstallDirRegKey HKCU "Software\MaaPetit" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MaaPetit"
!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_FINISHPAGE_RUN "$INSTDIR\MaaPetit.exe"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "English"

LangString Core ${LANG_SIMPCHINESE} "MaaPetit 程序文件（必需）"
LangString Core ${LANG_ENGLISH} "MaaPetit application (required)"
LangString StartMenu ${LANG_SIMPCHINESE} "开始菜单快捷方式"
LangString StartMenu ${LANG_ENGLISH} "Start menu shortcut"
LangString Desktop ${LANG_SIMPCHINESE} "桌面快捷方式"
LangString Desktop ${LANG_ENGLISH} "Desktop shortcut"
LangString Running ${LANG_SIMPCHINESE} "MaaPetit 或其内置 Python 正在运行。请先关闭程序，再继续安装或卸载。"
LangString Running ${LANG_ENGLISH} "MaaPetit or its embedded Python runtime is running. Close it before installing or uninstalling."
LangString InvalidPath ${LANG_SIMPCHINESE} "请选择独立的用户可写目录。不能使用磁盘根目录、系统临时目录或 Program Files。"
LangString InvalidPath ${LANG_ENGLISH} "Choose a separate writable user folder, outside drive roots, Temp and Program Files."
LangString KeepData ${LANG_SIMPCHINESE} "是否同时删除本目录中的配置、缓存和日志？选择“否”保留用户数据（推荐）。"
LangString KeepData ${LANG_ENGLISH} "Also delete configuration, cache and logs in this folder? Choose No to keep your data (recommended)."

; GetFullPathName normalizes .. and trailing separators before checking roots.
!macro SafeDirectory PREFIX
Function ${PREFIX}VerifyDirectory
  GetFullPathName $0 "$INSTDIR"
  !if "${PREFIX}" == "un."
    ${un.GetRoot} "$0" $1
  !else
    ${GetRoot} "$0" $1
  !endif
  StrCmp $0 "" invalid
  StrCmp $0 "$1\" invalid
  StrCmp $0 "$1" invalid
  StrCpy $2 $0 2
  StrCmp $2 "\\" invalid
  !insertmacro RejectTree "$TEMP"
  !insertmacro RejectTree "$PROGRAMFILES"
  !insertmacro RejectTree "$PROGRAMFILES64"
  !insertmacro RejectTree "$WINDIR"
  Return
invalid:
  SetErrors
FunctionEnd
!macroend
!macro RejectTree DIR
  GetFullPathName $2 "${DIR}"
  StrCmp $0 $2 invalid
  StrCpy $2 "$2\"
  StrLen $3 $2
  StrCpy $3 $0 $3
  StrCmp $3 $2 invalid
!macroend
!insertmacro SafeDirectory ""
!insertmacro SafeDirectory "un."

; NSIS 3's Unicode System plugin is 32-bit, PROCESSENTRY32W is 556 bytes.
; The uninstall manifest is a static file whitelist. Files added by later in-app ZIP/patch
; updates may remain after uninstall; this avoids deleting user files outside the manifest.
; Uses only Windows APIs and the bundled System plugin (no nsProcess dependency).
!macro CheckRunning PREFIX
Function ${PREFIX}CheckRunning
  System::Call 'kernel32::CreateToolhelp32Snapshot(i 2, i 0) p.r0'
  StrCmp $0 -1 blocked
  System::Alloc 556
  Pop $1
  StrCmp $1 0 close_blocked
  System::Call '*$1(i 556)'
  System::Call 'kernel32::Process32FirstW(p r0, p r1) i.r3'
loop:
  StrCmp $3 0 done
  System::Call '*$1(i, i, i.r4)'
  System::Call '*$1(i, i, i, p, i, i, i, i, i, &w260.r2)'
  StrCmp $2 "MaaPetit.exe" found
  StrCmp $INSTDIR "" next
  StrCmp $2 "python.exe" inspect_python
  StrCmp $2 "pythonw.exe" inspect_python
next:
  System::Call 'kernel32::Process32NextW(p r0, p r1) i.r3'
  Goto loop
inspect_python:
  System::Call 'kernel32::OpenProcess(i 0x1000, i 0, i r4) p.r5'
  StrCmp $5 0 next
  System::Alloc 1040
  Pop $6
  StrCmp $6 0 close_python
  System::Alloc 4
  Pop $7
  StrCmp $7 0 free_python_path
  System::Call '*$7(i 520)'
  System::Call 'kernel32::QueryFullProcessImageNameW(p r5, i 0, p r6, p r7) i.r8'
  StrCmp $8 0 free_python_length
  System::Call '*$6(&w520.r9)'
  GetFullPathName $R0 "$INSTDIR"
  StrCmp $R0 "" free_python_length
  StrLen $R2 $R0
  IntOp $R2 $R2 - 1
  StrCpy $R3 $R0 1 $R2
  StrCmp $R3 "\" python_path_normalized
  StrCpy $R0 "$R0\"
python_path_normalized:
  StrLen $R2 $R0
  StrCpy $R3 $9 $R2
  StrCmp $R0 $R3 python_found
free_python_length:
  System::Free $7
free_python_path:
  System::Free $6
close_python:
  System::Call 'kernel32::CloseHandle(p r5)'
  Goto next
python_found:
  System::Free $7
  System::Free $6
  System::Call 'kernel32::CloseHandle(p r5)'
  Goto found
found:
  System::Free $1
close_blocked:
  System::Call 'kernel32::CloseHandle(p r0)'
blocked:
  IfSilent silent_abort
  MessageBox MB_OK|MB_ICONEXCLAMATION "$(Running)"
silent_abort:
  SetErrorLevel 1
  Abort
done:
  System::Free $1
  System::Call 'kernel32::CloseHandle(p r0)'
FunctionEnd
!macroend
!insertmacro CheckRunning ""
!insertmacro CheckRunning "un."

Function .onInit
  SetRegView 64
  SetShellVarContext current
  StrCpy $LANGUAGE ${LANG_ENGLISH}
  System::Call 'kernel32::GetUserDefaultUILanguage() i.r0'
  IntOp $0 $0 & 1023
  ${If} $0 == 4
    StrCpy $LANGUAGE ${LANG_SIMPCHINESE}
  ${EndIf}
  Call CheckRunning
FunctionEnd
Function .onVerifyInstDir
  ClearErrors
  Call VerifyDirectory
  IfErrors 0 +2
    Abort
FunctionEnd

Section "$(Core)" SEC_CORE
  SectionIn RO
  Call CheckRunning
  ClearErrors
  Call VerifyDirectory
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONSTOP "$(InvalidPath)" /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ; Generated from a clean stage; never installs config/cache/logs/debug.
  !include "${INSTALL_FILES}"
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\MaaPetit" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "MaaPetit"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "Publisher" "MaaPetit contributors"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\MaaPetit.exe"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '$\"$INSTDIR\Uninstall.exe$\" /S'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" ${APP_SIZE_KIB}
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
SectionEnd
Section "$(StartMenu)" SEC_START
  CreateDirectory "$SMPROGRAMS\MaaPetit"
  CreateShortcut "$SMPROGRAMS\MaaPetit\MaaPetit.lnk" "$INSTDIR\MaaPetit.exe"
SectionEnd
Section /o "$(Desktop)" SEC_DESKTOP
  CreateShortcut "$DESKTOP\MaaPetit.lnk" "$INSTDIR\MaaPetit.exe"
SectionEnd

Function un.onInit
  SetRegView 64
  SetShellVarContext current
  Call un.CheckRunning
  ClearErrors
  Call un.VerifyDirectory
  IfErrors 0 +3
    SetErrorLevel 1
    Abort
FunctionEnd
Section "Uninstall"
  ; Delete only the installed runtime manifest, not arbitrary user files.
  !include "${UNINSTALL_FILES}"
  Delete "$SMPROGRAMS\MaaPetit\MaaPetit.lnk"
  RMDir "$SMPROGRAMS\MaaPetit"
  Delete "$DESKTOP\MaaPetit.lnk"
  Delete "$INSTDIR\Uninstall.exe"
  IfSilent keep_data
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "$(KeepData)" /SD IDNO IDNO keep_data
  RMDir /r "$INSTDIR\config"
  RMDir /r "$INSTDIR\cache"
  RMDir /r "$INSTDIR\logs"
  RMDir /r "$INSTDIR\debug"
keep_data:
  ; A portable copy must not remove another installation's registry entry.
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  StrCmp $0 $INSTDIR 0 +2
    DeleteRegKey HKCU "${UNINSTALL_KEY}"
  ReadRegStr $0 HKCU "Software\MaaPetit" "InstallDir"
  StrCmp $0 $INSTDIR 0 +2
    DeleteRegKey HKCU "Software\MaaPetit"
  RMDir "$INSTDIR"
SectionEnd
