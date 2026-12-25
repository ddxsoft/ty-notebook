#ifndef MyAppVersion
  #define MyAppVersion "0.8.0"
#endif
#ifndef MyStageDir
  #define MyStageDir "..\..\dist\stage"
#endif
#ifndef MyOutputDir
  #define MyOutputDir "..\..\dist"
#endif

[Setup]
AppId={{8C2E1B7F-9A40-4E3E-9F6A-2D1A5B7C8E90}
AppName=太乙笔记 (Taiyi Notebook)
AppVersion={#MyAppVersion}
AppPublisher=Taiyi Soft
DefaultDirName={localappdata}\Programs\TaiyiNotebook
DefaultGroupName=太乙笔记
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\..\assets\icon.ico
UninstallDisplayIcon={app}\TaiyiNotebook.exe
OutputDir={#MyOutputDir}
OutputBaseFilename=TaiyiNotebook-{#MyAppVersion}-windows-x64-setup
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式 (Create a desktop shortcut)"; GroupDescription: "附加选项:"

[Files]
Source: "{#MyStageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\太乙笔记"; Filename: "{app}\TaiyiNotebook.exe"
Name: "{group}\卸载太乙笔记"; Filename: "{uninstallexe}"
Name: "{autodesktop}\太乙笔记"; Filename: "{app}\TaiyiNotebook.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\TaiyiNotebook.exe"; Description: "立即启动太乙笔记 (Launch Taiyi Notebook)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Strictly delete ONLY application runtime files inside {app}.
; NEVER touch user data under {localappdata}\TaiyiNotebook\data.
Type: filesandordirs; Name: "{app}\runtime"
Type: files; Name: "{app}\bundle-manifest.json"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExistingExe: String;
  ResultCode: Integer;
begin
  Result := '';
  ExistingExe := ExpandConstant('{app}\TaiyiNotebook.exe');
  if FileExists(ExistingExe) then
  begin
    Exec(ExistingExe, '--stop', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(800);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ExistingExe: String;
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    ExistingExe := ExpandConstant('{app}\TaiyiNotebook.exe');
    if FileExists(ExistingExe) then
    begin
      Exec(ExistingExe, '--stop', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      Sleep(500);
    end;
  end;
end;
