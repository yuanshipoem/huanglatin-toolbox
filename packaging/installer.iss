; 黄拉丁工具箱 Inno Setup 6 安装脚本
; 由 tools/build_release.py 调用；也可手动：
;   iscc /DAppVersion=1.4.1 /DAppVersionNumeric=1.4.1.0 packaging\installer.iss
; 用户数据目录 %APPDATA%\HuangLatinToolbox 不随卸载删除。

#ifndef AppVersion
  #define AppVersion "1.4.1"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "1.4.1.0"
#endif

[Setup]
AppId={{B6F3E5D2-3B8A-4E0D-9D6C-2D8C4A7B9E10}
AppName=黄拉丁工具箱
AppVersion={#AppVersion}
AppVerName=黄拉丁工具箱 {#AppVersion}
AppPublisher=tony·黄
DefaultDirName={autopf}\黄拉丁工具箱
DefaultGroupName=黄拉丁工具箱
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=HuangLatinToolbox-Setup-{#AppVersion}
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\黄拉丁工具箱.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductVersion={#AppVersionNumeric}
VersionInfoDescription=黄拉丁工具箱 {#AppVersion} 安装程序
VersionInfoProductName=黄拉丁工具箱
; 需要中文安装界面时，把 ChineseSimplified.isl 放到 Inno Setup 的
; Languages 目录后，取消下面这一行并改用该语言文件。
; Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\黄拉丁工具箱.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\黄拉丁工具箱"; Filename: "{app}\黄拉丁工具箱.exe"
Name: "{autodesktop}\黄拉丁工具箱"; Filename: "{app}\黄拉丁工具箱.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\黄拉丁工具箱.exe"; Description: "启动 黄拉丁工具箱"; Flags: nowait postinstall skipifsilent
