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
; the app usually sits in the tray: it is closed for the update (see PrepareToInstall), never asked about
CloseApplications=force
RestartApplications=no
UninstallDisplayIcon={app}\Panchasutra.exe
LicenseFile=..\LICENSE
; the owner's logo (branding/): the mark up to 64 px, the full logo from 128 px; wizard pictures at 100% and 200%
SetupIconFile=..\flutter_app\windows\runner\resources\app_icon.ico
WizardImageFile=wizard_image.bmp,wizard_image_200.bmp
WizardSmallImageFile=wizard_small.bmp,wizard_small_200.bmp

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\Panchasutra\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; the AppUserModelID lets an unpackaged app show Windows notifications (the app sets the same ID at start-up)
Name: "{group}\Panchasutra"; Filename: "{app}\Panchasutra.exe"; AppUserModelID: "Kaalvakra.Panchasutra"
Name: "{group}\Uninstall Panchasutra"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Panchasutra"; Filename: "{app}\Panchasutra.exe"; Tasks: desktopicon

[UninstallRun]
; the app first: it starts the engine again when that stops
Filename: "{cmd}"; Parameters: "/C taskkill /IM Panchasutra.exe /F & taskkill /IM panchasutra-engine.exe /F"; Flags: runhidden; RunOnceId: "StopEngine"

[Run]
Filename: "{app}\Panchasutra.exe"; Description: "Start Panchasutra"; Flags: nowait postinstall skipifsilent

[Code]
// An update while the app is running (it is usually in the tray): close it and its engine before any file is replaced.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{cmd}'), '/C taskkill /IM Panchasutra.exe /F & taskkill /IM panchasutra-engine.exe /F', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(1000);
  Result := '';
end;
