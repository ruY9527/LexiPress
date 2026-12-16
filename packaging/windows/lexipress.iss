; ===========================================================================
;  LexiPress v3.2 · Inno Setup 6 安装向导脚本
;
;  构建命令（由 build_windows.ps1 自动调用）：
;      ISCC.exe /DMyAppVersion=3.2.0 packaging\windows\lexipress.iss
;
;  设计红线（plan/26 第 5.2 节）：
;   1. PrivilegesRequired=lowest —— 默认装到 %LOCALAPPDATA%\Programs\LexiPress，
;      全程零 UAC 弹窗；也允许有管理员权限的用户切换为全机安装。
;   2. 安装目录严格只读；用户数据库 / 文章 / 素材包 / .env 全在
;      %LOCALAPPDATA%\LexiPress（USER_DATA_ROOT），升级与卸载都不动它们。
;   3. AppId 固定 GUID —— 后续版本覆盖升级会被识别为同一软件，不装两份。
; ===========================================================================

#ifndef MyAppVersion
  #define MyAppVersion "3.4.0"
#endif

#define MyAppName "LexiPress"
#define MyAppPublisher "LexiPress Studio"
#define MyAppURL "https://github.com/ruy9527/LexiPress"
#define MyAppExeName "LexiPress.exe"
#define MyAppId "{{8D6B2A1E-9C4F-4E2A-9B31-5F8E7A2C1D09}"
#define SourceDir "..\..\release\LexiPress"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\LexiPress

; lowest = 默认无需管理员权限（装到当前用户目录，零 UAC 摩擦）
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline

; 32 位安装器可装到 x64 系统（程序本身由 PyInstaller 决定位数）
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

OutputDir=..\..\release
OutputBaseFilename=LexiPress-Setup-v{#MyAppVersion}-win64
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
SetupIconFile=..\..\assets\lexipress.ico
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
; 覆盖升级前自动关闭正在运行的旧版本，避免文件占用
AppMutex=LexiPressSingleInstanceMutex

[Languages]
; Inno Setup 6 官方安装包只自带英文；ChineseSimplified.isl 是社区翻译，未随附时自动退回英文，
; 保证「任何一台机器上 ISCC 都能编译成功」，不会因为缺一个 .isl 而整体失败。
#define ChineseIslPath AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl"
#if FileExists(ChineseIslPath)
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
; onedir 全量拷贝（LexiPress.exe + _internal/）
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{autoprograms}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[InstallDelete]
; 便携标记绝不能留在安装目录（否则安装版会被误判为便携版，把数据写进只读的 Program Files）
Type: files; Name: "{app}\portable.flag"

[UninstallDelete]
; 只清理安装目录内的构建期临时产物；用户数据（%LOCALAPPDATA%\LexiPress）绝不删除
Type: filesandordirs; Name: "{app}\_internal\__pycache__"

[Code]
// ---------------------------------------------------------------------------
// 升级安全：卸载时严格只删安装目录，用户文章 / 生词本 / PDF / 卡片 / .env 全部保留。
// 若用户手动勾选「同时删除用户数据」（默认不存在该选项），也不会被本脚本触发。
// ---------------------------------------------------------------------------
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  UserDataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    UserDataDir := ExpandConstant('{localappdata}\LexiPress');
    // 仅记录提示，不做任何删除：升级/重装后用户数据必须原样可用
    if DirExists(UserDataDir) then
      Log('保留用户数据目录：' + UserDataDir);
  end;
end;
