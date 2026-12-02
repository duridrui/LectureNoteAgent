; LectureNote Agent 설치 마법사 (Inno Setup 6)
;
;   ISCC.exe /DAppVersion=0.1.0 installer\LectureNoteAgent.iss     (보통은 installer\build.ps1 이 부른다)
;
; PyInstaller 가 만든 폴더(dist\LectureNoteAgent)를 그대로 설치한다.
; 버전은 build.ps1 이 pyproject.toml 에서 읽어 /DAppVersion 으로 넘긴다. 아래 값은 직접 돌릴 때의 기본값이다.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppName "LectureNote Agent"
#define AppDirName "LectureNoteAgent"
#define AppExe "LectureNoteAgent.exe"

[Setup]
; AppId 는 '같은 프로그램'을 알아보는 값이다. 바꾸면 새 판이 이전 설치를 덮지 못하고 따로 깔린다.
AppId={{6C0B1C0E-6E0B-4B63-9C1F-3D2B8E7A5F41}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
VersionInfoVersion={#AppVersion}
; 관리자 권한 없이 사용자별로 설치한다. 이때 {autopf} 는 %LOCALAPPDATA%\Programs 이고,
; 제어판 등록도 HKEY_CURRENT_USER 아래에 된다.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppDirName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
; 설치 파일 자체의 아이콘. 바로가기와 제어판 목록은 실행 파일에 든 같은 아이콘을 쓴다.
SetupIconFile=app.ico
; 묶음에 든 Node.js 와 받아쓰기 라이브러리가 64비트 전용이다.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=LectureNoteAgent-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\{#AppDirName}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; 라이선스(GPL-3.0 전문)와 함께 든 구성 요소의 고지문. 묶음에 든 FFmpeg·x264·x265 가 GPL 이라 설치 폴더에 같이 둔다.
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; 제거할 때는 설치한 파일과 바로가기, 제어판 등록, 앱이 받아 둔 GPU 라이브러리(다시 받을 수 있는 1.7GB 남짓)만 지운다.
; 사용자가 만든 자료(문서\LectureNoteAgent 의 강의 폴더, %APPDATA%\LectureNoteAgent\settings.json)는 남긴다.
[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\LectureNoteAgent\cuda"
Type: dirifempty; Name: "{localappdata}\LectureNoteAgent"
