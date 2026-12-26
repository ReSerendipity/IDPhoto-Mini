; IDPhoto-Mini 桌面版 NSIS 当前用户安装器
; 编译：makensis /DAPP_VERSION=... /DSRC_DIR=... /DOUT_DIR=... /DSRC_DATA=... /DSRC_SHELL=... /DSRC_7ZA=... /DAPP_ICON=... setup.nsi
; 必须用 UTF-8 BOM 保存（含中文 DetailPrint / MessageBox）。
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "StrFunc.nsh"
; CLI global command: PATH add/remove needs string search/replace.
; Install and uninstall functions must use separate StrFunc bindings.
${Using:StrFunc} StrStr
${Using:StrFunc} UnStrStr
${Using:StrFunc} UnStrRep

!define APP_NAME "IDPhoto-Mini"
!define APP_DISPLAY_NAME "IDPhoto-Mini 证件照工作台"
!define APP_EXE "IDPhoto-Mini.exe"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\IDPhoto-Mini"
!define APP_REG_KEY "Software\IDPhoto-Mini"
!define USER_DATA_DIR "$LOCALAPPDATA\IDPhoto-Mini"
!define DATA_PREFIX "IDPhoto-Mini-Data.7z"

!ifndef APP_VERSION
  !define APP_VERSION "0.1.0"
!endif
!ifndef OUT_DIR
  !define OUT_DIR "."
!endif
!ifndef SRC_DIR
  !define SRC_DIR "..\..\dist\desktop-staging"
!endif
!ifndef SRC_DATA
  !error "缺少 -DSRC_DATA=<IDPhoto-Mini-Data.7z.001 路径>（编译期需内嵌数据卷）"
!endif
!ifndef SRC_SHELL
  !error "缺少 -DSRC_SHELL=<IDPhoto-Mini.exe 路径>"
!endif
!ifndef SRC_7ZA
  !define SRC_7ZA "7za.exe"
!endif
!ifndef APP_ICON
  !define APP_ICON "..\..\desktop\src-tauri\icons\icon.ico"
!endif

Name "${APP_DISPLAY_NAME}"
OutFile "${OUT_DIR}\${APP_NAME}-Setup-v${APP_VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
InstallDirRegKey HKCU "${APP_REG_KEY}" "InstallDir"
RequestExecutionLevel user
SetCompressor lzma
CRCCheck on
BrandingText "${APP_NAME}"

Var StartMenuFolder
Var TOOLSDIR
Var KEEP_DATA

; ---------- FAM-08：安装结果文件（应用更新助手读取；无结果视为失败） ----------
Function WriteUpdateSuccess
  ReadEnvStr $0 "FAMILY_UPDATE_RESULT"
  ${If} $0 != ""
    FileOpen $1 "$0" w
    FileWrite $1 "{$\"success$\":true,$\"exit_code$\":0,$\"version$\":$\"${APP_VERSION}$\"}"
    FileClose $1
  ${EndIf}
FunctionEnd

Function .onInstFailed
  ReadEnvStr $0 "FAMILY_UPDATE_RESULT"
  ${If} $0 != ""
    FileOpen $1 "$0" w
    FileWrite $1 "{$\"success$\":false,$\"exit_code$\":1,$\"version$\":$\"${APP_VERSION}$\"}"
    FileClose $1
  ${EndIf}
FunctionEnd

; ---------- CLI global command: append $INSTDIR to HKCU PATH (idempotent) ----------
Function AddToUserPath
  Push $0
  Push $1
  Push $2
  Push $3
  ReadRegStr $1 HKCU "Environment" "Path"
  ; 全包围匹配：只在独立条目不存在时追加，避免误判 C:\IDPhoto-Mini-Extra。
  StrCpy $0 ";$1;"
  ${StrStr} $2 "$0" ";$INSTDIR;"
  ${If} $2 == ""
    ${If} $1 == ""
      StrCpy $1 "$INSTDIR"
    ${Else}
      StrCpy $3 "$1" 1 -1
      ${If} $3 == ";"
        StrCpy $1 "$1$INSTDIR"
      ${Else}
        StrCpy $1 "$1;$INSTDIR"
      ${EndIf}
    ${EndIf}
    WriteRegExpandStr HKCU "Environment" "Path" "$1"
    SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
    DetailPrint "已将 CLI 命令目录加入当前用户 PATH: $INSTDIR"
  ${Else}
    DetailPrint "CLI 命令目录已在当前用户 PATH 中，跳过"
  ${EndIf}
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; ---------- Uninstall: remove only the exact $INSTDIR PATH entry ----------
Function un.RemoveFromUserPath
  Push $0
  Push $1
  Push $2
  Push $3
  ReadRegStr $1 HKCU "Environment" "Path"
  StrCpy $0 ";$1;"
  ${UnStrStr} $2 "$0" ";$INSTDIR;"
  ${IfNot} $2 == ""
    ${UnStrRep} $0 "$0" ";$INSTDIR;" ";"
    un.idphoto_collapse_semis:
      ${UnStrRep} $3 "$0" ";;" ";"
      StrCpy $0 "$3"
      ${UnStrStr} $2 "$0" ";;"
      ${IfNot} $2 == ""
        Goto un.idphoto_collapse_semis
      ${EndIf}
    StrCpy $3 "$0" 1
    ${If} $3 == ";"
      StrCpy $0 "$0" "" 1
    ${EndIf}
    StrCpy $3 "$0" 1 -1
    ${If} $3 == ";"
      StrCpy $0 "$0" -1
    ${EndIf}
    WriteRegExpandStr HKCU "Environment" "Path" "$0"
    SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
    DetailPrint "已从当前用户 PATH 移除 CLI 命令目录: $INSTDIR"
  ${EndIf}
  Pop $3
  Pop $2
  Pop $1
  Pop $0
FunctionEnd

; ---------- 终止运行中的壳与 Python 子进程 ----------
!macro KillRunning
  DetailPrint "检测到 ${APP_NAME} 可能正在运行，正在终止..."
  nsExec::ExecToLog 'taskkill /f /im ${APP_EXE} /T'
  Pop $0
  Sleep 1500
!macroend

; ---------- MUI 页面 ----------
!define MUI_ABORTWARNING
!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${SRC_DIR}\app\LICENSE"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_STARTMENU "Application" $StartMenuFolder
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行 ${APP_DISPLAY_NAME}"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

; ---------- 安装 ----------
Section "${APP_DISPLAY_NAME}" SEC_APP
  StrCpy $TOOLSDIR "$TEMP\idphoto-mini-installer"
  RMDir /r "$TOOLSDIR"
  CreateDirectory "$TOOLSDIR"

  !insertmacro KillRunning

  ; 数据卷与独立 7za 先落到临时工具目录，再解压到安装目录
  SetOutPath "$TOOLSDIR"
  File /oname=7za.exe "${SRC_7ZA}"
  ; 数据卷本身已是 7z 压缩体，安装器内嵌时不再二次压缩（省编译时间与内存）
  SetCompress off
  File /oname=${DATA_PREFIX}.001 "${SRC_DATA}"
  SetCompress auto

  ${IfNot} ${FileExists} "$TOOLSDIR\${DATA_PREFIX}.001"
    ${IfNot} ${Silent}
      MessageBox MB_ICONSTOP "缺少数据卷 ${DATA_PREFIX}.001，安装器可能已损坏，请重新获取。"
    ${EndIf}
    Abort
  ${EndIf}

  CreateDirectory "$INSTDIR"
  DetailPrint "正在解压应用与运行时（视磁盘速度约需 1-3 分钟）..."
  ExecWait '"$TOOLSDIR\7za.exe" x "$TOOLSDIR\${DATA_PREFIX}.001" -o"$INSTDIR" -y -bso0 -bsp0' $0
  Delete "$TOOLSDIR\${DATA_PREFIX}.001"
  Delete "$TOOLSDIR\7za.exe"
  ${If} $0 != 0
    ${IfNot} ${Silent}
      MessageBox MB_ICONSTOP "数据解压失败（7z 错误码 $0）。请检查磁盘空间与数据卷完整性（SHA256SUMS）。"
    ${EndIf}
    Abort
  ${EndIf}

  ; 壳 exe（数据卷只含 app/，不含壳）
  SetOutPath "$INSTDIR"
  File /oname=${APP_EXE} "${SRC_SHELL}"
  ${IfNot} ${FileExists} "$INSTDIR\${APP_EXE}"
    ${IfNot} ${Silent}
      MessageBox MB_ICONSTOP "安装异常：未找到 ${APP_EXE}。"
    ${EndIf}
    Abort
  ${EndIf}

  ; 用户数据目录（权重/数据/日志）安装期创建，覆盖安装保留
  CreateDirectory "${USER_DATA_DIR}"
  CreateDirectory "${USER_DATA_DIR}\weights"
  CreateDirectory "${USER_DATA_DIR}\data"
  CreateDirectory "${USER_DATA_DIR}\logs"

  ; CLI global command: shim lives at the install root (the PATH entry).
  SetOutPath "$INSTDIR"
  File "idphoto.cmd"
  Call AddToUserPath

  ; 快捷方式（桌面 + 开始菜单）
  !insertmacro MUI_STARTMENU_WRITE_BEGIN Application
    CreateDirectory "$SMPROGRAMS\$StartMenuFolder"
    CreateShortcut "$SMPROGRAMS\$StartMenuFolder\${APP_DISPLAY_NAME}.lnk" "$INSTDIR\${APP_EXE}"
    ; $SYSDIR is known at compile time; COMSPEC is not.
    CreateShortcut "$SMPROGRAMS\$StartMenuFolder\IDPhoto-Mini CLI.lnk" "$SYSDIR\cmd.exe" '/k "$INSTDIR\idphoto.cmd" --help'
  !insertmacro MUI_STARTMENU_WRITE_END
  CreateShortcut "$DESKTOP\${APP_DISPLAY_NAME}.lnk" "$INSTDIR\${APP_EXE}"

  ; HKCU 注册
  WriteRegStr HKCU "${APP_REG_KEY}" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_DISPLAY_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "ReSerendipity"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  WriteRegStr HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" 307610

  WriteUninstaller "$INSTDIR\uninstall.exe"

  ; ---------- 自更新第 7 步：安装完自动拉起应用 ----------
  ; 应用内更新器下载完整包后以 `/S /RELAUNCH` 启动本安装器。
  ${StrStr} $0 "$CMDLINE" "/RELAUNCH"
  ${If} $0 != ""
    DetailPrint "更新安装完成，正在重新启动 IDPhoto-Mini..."
    Exec '"$INSTDIR\${APP_EXE}"'
  ${EndIf}
  Call WriteUpdateSuccess
  RMDir /r "$TOOLSDIR"
SectionEnd

; ---------- 版本信息 ----------
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "${APP_DISPLAY_NAME}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileDescription" "${APP_DISPLAY_NAME} 安装程序"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "CompanyName" "ReSerendipity"
VIAddVersionKey "LegalCopyright" "Copyright (C) 2026 ReSerendipity"

; ---------- 卸载 ----------
Section "Uninstall"
  !insertmacro KillRunning

  Delete "$DESKTOP\${APP_DISPLAY_NAME}.lnk"
  !insertmacro MUI_STARTMENU_GETFOLDER Application $StartMenuFolder
  Delete "$SMPROGRAMS\$StartMenuFolder\IDPhoto-Mini CLI.lnk"
  Delete "$SMPROGRAMS\$StartMenuFolder\${APP_DISPLAY_NAME}.lnk"
  RMDir "$SMPROGRAMS\$StartMenuFolder"

  ; CLI global command: exact removal before registry keys are deleted.
  Call un.RemoveFromUserPath
  Delete "$INSTDIR\idphoto.cmd"
  DeleteRegKey HKCU "${APP_REG_KEY}"
  DeleteRegKey HKCU "${UNINST_KEY}"

  ; 保留用户数据：静默卸载默认保留（/SD IDYES），交互卸载默认答「是」
  StrCpy $KEEP_DATA "1"
  MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON1 \
    "是否保留用户数据（模型权重、数据与日志）？$\r$\n选择「是」保留，选择「否」一并删除 ${USER_DATA_DIR}。" \
    /SD IDYES IDYES idphoto_keep_data
  StrCpy $KEEP_DATA "0"
  idphoto_keep_data:

  ; 只删程序：app/ 代码与 runtime、壳 exe、卸载器
  RMDir /r "$INSTDIR\app"
  Delete "$INSTDIR\${APP_EXE}"
  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR"
  StrCpy $R0 0
  ${DoWhile} ${FileExists} "$INSTDIR\${APP_EXE}"
    IntOp $R0 $R0 + 1
    ${If} $R0 >= 15
      ${Break}
    ${EndIf}
    Sleep 1000
    Delete "$INSTDIR\${APP_EXE}"
  ${Loop}

  ${If} $KEEP_DATA == "0"
    DetailPrint "按用户选择删除用户数据：${USER_DATA_DIR}"
    RMDir /r "${USER_DATA_DIR}"
  ${Else}
    DetailPrint "已保留用户数据：${USER_DATA_DIR}"
  ${EndIf}

  ; 兜底：卸载器退出后延迟清理仍被句柄占用的安装目录
  nsExec::Exec 'cmd /c ping -n 4 127.0.0.1 >nul & rd /s /q "$INSTDIR"'
  Pop $0
SectionEnd
