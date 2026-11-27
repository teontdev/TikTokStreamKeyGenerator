; Per-user installer for the Nuitka bundle. Built by scripts\build_release.py --installer.
; Values below can be overridden with ISCC /DAppVersion=... /DSourceDir=... /DOutputDir=...
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\TiktokStreamKeyGenerator.dist"
#endif
#ifndef OutputDir
  #define OutputDir "..\artifacts"
#endif

[Setup]
AppId={{283242E3-2C44-4ED3-B349-865D86842B7B}
AppName=TikTok Stream Key Generator
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\TikTokStreamKeyGenerator
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=TiktokStreamKeyGenerator-Setup-{#AppVersion}
SetupIconFile=..\assets\app-icon.ico
UninstallDisplayIcon={app}\TiktokStreamKeyGenerator.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; The app holds this mutex while running. Setup asks the user to close it instead of killing it,
; because closing the panel must not be done silently while background agents are live (spec D17).
AppMutex=TikTokStreamKeyGenerator.Running
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\TikTok Stream Key Generator"; Filename: "{app}\TiktokStreamKeyGenerator.exe"
Name: "{autodesktop}\TikTok Stream Key Generator"; Filename: "{app}\TiktokStreamKeyGenerator.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\TiktokStreamKeyGenerator.exe"; Description: "{cm:LaunchProgram,TikTok Stream Key Generator}"; Flags: nowait postinstall skipifsilent
