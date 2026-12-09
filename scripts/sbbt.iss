; SBBTracker installer (Inno Setup 6). Built by scripts/build-windows.ps1 from dist\release\SBBTracker.
; Per-user install (no admin prompt) into %LocalAppData%\Programs\SBBTracker, like Hearthstone Deck Tracker.

; MyAppName names the install folder, shortcuts and startup entry; keep it. MyAppDisplayName is only shown.
#define MyAppName "SBBTracker"
#define MyAppDisplayName "SBBTracker: Revival Edition"
; MyAppVersion comes from sbbtracker/version.py via build-windows.ps1 (/DMyAppVersion=...); this is only a fallback.
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#define MyAppPublisher "SBBTracker (community fork)"
#define MyAppURL "https://github.com/JakeMountain/SBBTracker"
#define MyAppExeName "SBBTracker.exe"
#define Staging "..\dist\release\SBBTracker"

[Setup]
; New AppId so this never collides with an install of the original v4.16.1 (which lives in Program Files).
AppId={{8B6C3E52-2F4A-4C3B-9A61-5D7E0C1F4A27}
AppName={#MyAppDisplayName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppDisplayName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#MyAppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableWelcomePage=yes
UninstallDisplayIcon={app}\bin\{#MyAppExeName}
UninstallDisplayName={#MyAppDisplayName}
OutputDir=..\dist
OutputBaseFilename=SBBTracker_installer
SetupIconFile=..\assets\sbbt.ico
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; so Explorer notices the .sbbfight association below
ChangesAssociations=yes
; Lets the in-app updater run "/SILENT /RESTARTAPPLICATIONS" and get the tracker back afterwards.
CloseApplications=yes
RestartApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "startup"; Description: "Start SBBTracker when I sign in to Windows"; GroupDescription: "Startup:"; Flags: unchecked

[InstallDelete]
; Clear the previous build so stale libraries never mix with a new one on upgrade.
Type: filesandordirs; Name: "{app}\bin"

[Files]
Source: "{#Staging}\bin\*"; DestDir: "{app}\bin"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Staging}\assets\*"; DestDir: "{app}\assets"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#Staging}\cards\*"; DestDir: "{app}\cards"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\bin\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\bin\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Double-clicking a shared fight (.sbbfight) opens it in the tracker. Per-user, like the install.
Root: HKCU; Subkey: "Software\Classes\.sbbfight"; ValueType: string; ValueName: ""; ValueData: "SBBTracker.Fight"; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Classes\SBBTracker.Fight"; ValueType: string; ValueName: ""; ValueData: "Storybook Brawl shared fight"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\SBBTracker.Fight\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\bin\{#MyAppExeName},0"
Root: HKCU; Subkey: "Software\Classes\SBBTracker.Fight\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\bin\{#MyAppExeName}"" ""%1"""
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#MyAppName}"; ValueData: """{app}\bin\{#MyAppExeName}"""; Flags: uninsdeletevalue; Tasks: startup

[Run]
; No skipifsilent: the in-app updater exits and runs this installer with /SILENT, so relaunch afterwards.
Filename: "{app}\bin\{#MyAppExeName}"; Description: "Launch {#MyAppDisplayName}"; Flags: nowait postinstall
