; Installationsprogramm für Windows (Inno Setup 6). Bauen: iscc /DVersion=0.1.0 packaging\finanzen.iss
; Installiert nur für den angemeldeten Benutzer, damit keine Administratorrechte nötig sind.

#ifndef Version
  #error Version fehlt: iscc /DVersion=...
#endif

[Setup]
AppId={{7C1E5B0A-3C0B-4B0E-9B57-5F2C9E0D8A41}
AppName=Finanzen
AppVersion={#Version}
AppVerName=Finanzen {#Version}
VersionInfoVersion={#Version}
DefaultDirName={autopf}\Finanzen
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; So wenig Fragen wie möglich: nur Desktop-Symbol, dann „Installieren“.
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
CloseApplications=force
RestartApplications=no
SetupIconFile=finanzen.ico
UninstallDisplayIcon={app}\Finanzen.exe
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=Finanzen-Setup

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktop"; Description: "Symbol auf dem Desktop anlegen"

[InstallDelete]
; Beim Aktualisieren keine Reste der alten Version mitschleppen. Die Finanzdaten liegen woanders.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Finanzen\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Finanzen\Finanzen"; Filename: "{app}\Finanzen.exe"
Name: "{autoprograms}\Finanzen\Finanzen ausprobieren (erfundene Daten)"; Filename: "{app}\Finanzen.exe"; Parameters: "--demo"
Name: "{autodesktop}\Finanzen"; Filename: "{app}\Finanzen.exe"; Tasks: desktop

[Run]
Filename: "{app}\Finanzen.exe"; Description: "Finanzen jetzt starten"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{app}\Finanzen.exe"; Parameters: "--beenden"; RunOnceId: "Beenden"

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { Eine laufende ältere Version sauber beenden, sonst sind ihre Dateien gesperrt. }
  if FileExists(ExpandConstant('{app}\Finanzen.exe')) then
    Exec(ExpandConstant('{app}\Finanzen.exe'), '--beenden', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usPostUninstall) and not UninstallSilent and DirExists(ExpandConstant('{userappdata}\Finanzen')) then
    MsgBox('Das Programm ist entfernt. Deine Finanzdaten sind noch da, verschlüsselt im Ordner' + #13#10#13#10 +
           ExpandConstant('{userappdata}\Finanzen') + #13#10#13#10 +
           'Installierst du Finanzen wieder, geht es dort weiter. Brauchst du sie nicht mehr, lösche den Ordner.',
           mbInformation, MB_OK);
end;
