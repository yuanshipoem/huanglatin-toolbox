; 黄拉丁工具箱 Inno Setup 6 安装脚本
; 由 tools/build_release.py 调用；也可手动：
;   iscc /DAppVersion=1.4.4 /DAppVersionNumeric=1.4.4.0 packaging\installer.iss
; 用户数据目录 %APPDATA%\HuangLatinToolbox 不随卸载删除。

#ifndef AppVersion
  #define AppVersion "1.4.4"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "1.4.4.0"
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
Source: "..\dist\黄拉丁工具箱.exe"; DestDir: "{app}"; Flags: ignoreversion; AfterInstall: VerifyInstalledExe

[Icons]
Name: "{group}\黄拉丁工具箱"; Filename: "{app}\黄拉丁工具箱.exe"
Name: "{autodesktop}\黄拉丁工具箱"; Filename: "{app}\黄拉丁工具箱.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\黄拉丁工具箱.exe"; Description: "启动 黄拉丁工具箱"; Flags: nowait postinstall skipifsilent

[Code]
// 旧版本可能仍在托盘里运行，此时 Windows 会锁住 exe，Inno 的
// CloseApplications 不一定会处理托盘程序。这里在复制文件前强制结束它，
// 并反复确认没有残留进程，避免出现「安装信息已是新版、程序文件还是旧版」。
function KillRunningApp: Boolean;
var
  ResultCode: Integer;
  Attempt: Integer;
begin
  Result := True;
  for Attempt := 1 to 3 do
  begin
    if not Exec('taskkill.exe', '/F /T /IM "黄拉丁工具箱.exe"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    begin
      Result := False;
      Exit;
    end;
    if ResultCode = 128 then
      Exit;  // 已经没有任何同名进程
    if ResultCode <> 0 then
    begin
      Result := False;
      Exit;
    end;
    Sleep(400);
  end;
  // 三轮都还能杀到进程，说明还有进程残留或反复启动，交给用户处理。
  Result := False;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not KillRunningApp then
    Result := '无法自动关闭正在运行的黄拉丁工具箱。' + #13#10 +
      '请先在托盘图标右键退出程序（或在任务管理器结束“黄拉丁工具箱.exe”），然后重新运行安装程序。';
end;

// 安装完主程序后立即校验文件版本，确保旧 exe 确实被替换掉了。
procedure VerifyInstalledExe;
var
  Version: String;
  AppFile: String;
begin
  AppFile := ExpandConstant('{app}\黄拉丁工具箱.exe');
  if not GetVersionNumbersString(AppFile, Version) then
    RaiseException('安装校验失败：没有找到已安装的“黄拉丁工具箱.exe”，或无法读取文件版本。请重新运行安装程序。');
  if (Version <> '{#AppVersion}') and (Pos('{#AppVersion}.', Version) <> 1) then
    RaiseException(Format('安装校验失败：程序文件版本仍是 %s，本安装包应为 %s。请先完全退出旧程序，再重新安装。', [Version, '{#AppVersion}']));
end;
