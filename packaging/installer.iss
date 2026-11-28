; packaging/installer.iss — Inno Setup script for the Windows installer.
;
; Compiles dist\OwnVoiceReader-Setup-x86_64.exe from the PyInstaller one-dir bundle
; (dist\OwnVoiceReader\). Compile with:  iscc packaging\installer.iss
; (the driver is packaging\make_installer.ps1, which installs Inno Setup if absent).
;
; The onedir must be copied WHOLE — the launcher exe must stay beside its _internal\
; sibling — so we install the folder recursively. SolidCompression + lzma2/max
; re-compresses the already-packed onedir to keep the setup size down.
;
; Paths are relative to this .iss (packaging/), so ..\dist == <repo>/dist.

#define AppName "OwnVoiceReader"
#define AppExe "OwnVoiceReader.exe"
#define Onedir "..\dist\" + AppName

; The version is passed in by the driver (packaging/make_installer.ps1) via a
; preprocessor define (/DAppVersion=...), which reads it from pyproject.toml —
; so it is NEVER hardcoded here. A default keeps `iscc installer.iss` working
; standalone for a manual build.
#ifndef AppVersion
#define AppVersion "0.0.0"
#endif

[Setup]
; A fixed GUID identifies the app for uninstall; keep it stable across versions.
; No braces: AppId takes any unique string (the {{...}} wrapping is a legacy
; Windows-registry convention, not required in Inno Setup 6).
AppId=B2F4C8A1-7D3E-4A9C-9E2B-1F6A3C5D8E01
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Paulo Viviurka do Carmo
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=OwnVoiceReader-Setup-x86_64
; DROPPED optional directives (kept the .iss minimal so it compiles on the runner's ISCC):
; the choco-latest Inno Setup (6.7.1 on windows-latest, 2026-11) rejects the OPTIONAL
; `Architectures` and `DiskSpaceReq` [Setup] directives with "Unrecognized [Setup] section
; directive ..." even though both are valid in earlier 6.x — the runner's ISCC is what's
; misbehaving, not the script. Both are optional: Inno Setup 6's default target on an x64
; runner IS x64 (Architectures), and its default disk-space guard covers ours (DiskSpaceReq).
; The essential directives (AppId/AppName/AppVersion/DefaultDir/OutputDir/Compression/
; SolidCompression/UninstallDisplayIcon) all compile fine.
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}

[Files]
Source: "{#Onedir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
  GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName} now"; \
  Flags: nowait postinstall skipifsilent
