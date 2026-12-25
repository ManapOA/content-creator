[Setup]
AppName=Content Creator
AppVersion=0.2.0
DefaultDirName={localappdata}\Programs\ContentCreator
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename=ContentCreator-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
DisableProgramGroupPage=yes
[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
[Files]
Source: "{#RuntimeDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\src\content_creator\*"; DestDir: "{app}\content_creator"; Excludes: "__pycache__"; Flags: ignoreversion
Source: "..\src\content_creator\ui\*"; DestDir: "{app}\content_creator\ui"; Flags: ignoreversion
Source: "..\studio_launcher.py"; DestDir: "{app}"
Source: "desktop.py"; DestDir: "{app}"
[Icons]
Name: "{userdesktop}\Content Creator"; Filename: "{app}\pythonw.exe"; Parameters: """{app}\desktop.py"" start"; WorkingDir: "{app}"
Name: "{userprograms}\Content Creator\Content Creator"; Filename: "{app}\pythonw.exe"; Parameters: """{app}\desktop.py"" start"; WorkingDir: "{app}"
Name: "{userprograms}\Content Creator\Остановить студию"; Filename: "{app}\pythonw.exe"; Parameters: """{app}\desktop.py"" stop"; WorkingDir: "{app}"
[Run]
Filename: "{app}\pythonw.exe"; Parameters: """{app}\desktop.py"" start"; Description: "Запустить Content Creator"; Flags: nowait postinstall skipifsilent
