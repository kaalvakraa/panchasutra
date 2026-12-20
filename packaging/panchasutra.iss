; Inno Setup script for the Panchasutra Windows installer. Built by .github/workflows/windows-installer.yml:
;   iscc /DAppVersion=0.1.0 packaging\panchasutra.iss
; dist\Panchasutra holds the Flutter app (Panchasutra.exe) and the scanner engine (engine\panchasutra-engine.exe).
; It installs for the current user only (no admin rights needed) and keeps your data
; (%LOCALAPPDATA%\Panchasutra\data) when you uninstall.
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6F0C3B2E-6A4D-4C59-9B1E-5A8C2D7F3E41}
AppName=Panchasutra
AppVersion={#AppVersion}
AppPublisher=Panchasutra
DefaultDirName={localappdata}\Programs\Panchasutra
DefaultGroupName=Panchasutra
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Panchasutra-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName=Panchasutra
LicenseFile=..\LICENSE

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\Panchasutra\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Panchasutra"; Filename: "{app}\Panchasutra.exe"
Name: "{group}\Uninstall Panchasutra"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Panchasutra"; Filename: "{app}\Panchasutra.exe"; Tasks: desktopicon

[UninstallRun]
Filename: "{cmd}"; Parameters: "/C taskkill /IM panchasutra-engine.exe /F"; Flags: runhidden; RunOnceId: "StopEngine"

[Run]
Filename: "{app}\Panchasutra.exe"; Description: "Start Panchasutra"; Flags: nowait postinstall skipifsilent
