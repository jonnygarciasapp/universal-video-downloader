; Script de Instalacao - Universal Video Downloader (Inno Setup 6)

#define MyAppName "Universal Video Downloader"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Video Downloader"
#define MyAppExeName "VideoDownloader.exe"

[Setup]
AppId={{8F24D9C1-7E42-4B3A-9E6D-3A1F5B2C8E40}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\UniversalVideoDownloader
UsePreviousAppDir=yes
DirExistsWarning=no
DisableProgramGroupPage=yes
CloseApplications=force
RestartApplications=no
OutputBaseFilename=Instalador-VideoDownloader
OutputDir=..
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=app.ico
VersionInfoVersion=1.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=Instalador do Universal Video Downloader
VersionInfoCopyright=Copyright (C) 2026

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\_stage\VideoDownloader\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
