; Inno Setup script for the Panchasutra Windows installer. Built by .github/workflows/windows-installer.yml:
;   iscc /DAppVersion=0.1.0 packaging\panchasutra.iss
; dist\Panchasutra holds the Flutter app (Panchasutra.exe) and the scanner engine (engine\panchasutra-engine.exe).
; It installs for the current user only (no admin rights needed) and keeps your data
; (%LOCALAPPDATA%\Panchasutra\data) when you uninstall, unless you say it should go too.
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6F0C3B2E-6A4D-4C59-9B1E-5A8C2D7F3E41}
AppName=Panchasutra
AppVersion={#AppVersion}
AppPublisher=Panchasutra
AppPublisherURL=https://github.com/kaalvakraa/panchasutra
AppSupportURL=https://github.com/kaalvakraa/panchasutra/issues
AppUpdatesURL=https://github.com/kaalvakraa/panchasutra/releases
; 64-bit Windows 10 or 11: on anything else it would install and then not start
ArchitecturesAllowed=x64compatible
MinVersion=10.0.17763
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
InfoBeforeFile=before_you_start.txt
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
; a year of NSE's daily files for the NSE cash 2000 list, when the file lies beside this setup (tools/nse2000_pack.py): no download needed then
Source: "{src}\nse2000-data.pack"; DestDir: "{app}"; Flags: external ignoreversion skipifsourcedoesntexist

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

// Uninstalling keeps your data for a later install, and asks. Silent uninstalls keep it.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DirExists(ExpandConstant('{localappdata}\Panchasutra')) then
    if SuppressibleMsgBox('Also delete your Panchasutra data?' + #13#10#13#10 +
        'This removes the price history, paper trades, notes, your own scripts and the saved broker keys. It cannot be undone.' + #13#10#13#10 +
        'Choose No to keep them for a later install.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
      DelTree(ExpandConstant('{localappdata}\Panchasutra'), True, True, True);
end;
