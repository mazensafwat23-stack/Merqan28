; سكريبت Inno Setup لبناء "MERQAN Setup.exe" — مُثبِّت عادي بأيقونة واختصارات
; يحتاج تثبيت Inno Setup مرة واحدة على جهازك (مجاني): https://jrsoftware.org/isdl.php
; لا تُعدّل هذا الملف يدويًا إلا إذا عرفت ما تفعل؛ build_exe.bat يستدعيه تلقائيًا.

#define MyAppName "MERQAN"
#define MyAppVersion "28"
#define MyAppExeName "MerqanERP.exe"

[Setup]
AppId={{8B6B1B1E-6D1B-4B7E-9B0C-8C6D6E0B3A28}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=MERQAN
DefaultDirName={localappdata}\Programs\MerqanERP
DefaultGroupName=MERQAN
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist_customer
OutputBaseFilename=MERQAN_Setup
SetupIconFile=app-icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Languages]
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"

[Files]
Source: "dist_customer\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "public\*"; DestDir: "{app}\public"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "fonts\*"; DestDir: "{app}\fonts"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\MERQAN"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\MERQAN"; Filename: "{app}\{#MyAppExeName}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "تشغيل MERQAN الآن"; Flags: nowait postinstall skipifsilent
