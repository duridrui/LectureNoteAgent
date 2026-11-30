# LectureNote Agent 설치 파일을 한 번에 만든다.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\build.ps1 [-Python <python.exe>]
#
# 하는 일
#   1) 휴대용 Node.js(zip)를 받아 SHA256 을 확인하고 node.exe 만 installer\build\node 로
#   2) 그 Node 의 npm 으로 filesystem MCP 서버를 받아 installer\build\node\node_modules 로
#   3) PyInstaller 로 dist\LectureNoteAgent 폴더를 만든다
#   4) Inno Setup(ISCC)으로 installer\Output\LectureNoteAgent-Setup-<버전>.exe 를 만든다
#
# 미리 필요한 것
#   - Python 3.12 가상환경에  pip install -e ".[local-whisper]" pyinstaller
#     (로컬 받아쓰기를 빼려면 ".[local-whisper]" 대신 "." — 묶음이 작아진다)
#   - Inno Setup 6
# 이 파일은 UTF-8(BOM)으로 저장한다. Windows PowerShell 5.1 은 BOM 이 없으면 한글을 잘못 읽는다.

param(
    # 의존성과 PyInstaller 가 설치된 파이썬. 가상환경을 켠 상태라면 기본값으로 된다.
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # 내려받기 진행 막대가 속도를 크게 떨어뜨린다

# 판을 고정한다. Node 를 올리면 해시도 함께 바꾼다. 서버 판은 installer\mcp-server\package.json 과 잠금 파일,
# src\lecture_note_agent\mcp_files.py 의 SERVER_VERSION 세 곳이 같아야 한다.
$NodeVersion = 'v24.22.3'
$NodeSha256 = 'e612af99f626ab415ea225af6bce5c971feb448cb5cae250bb1c3fa50c5f7d9f'
$ServerPackage = '@modelcontextprotocol/server-filesystem'
$ServerVersion = '2.4.1'

$Repo = Split-Path -Parent $PSScriptRoot
$Build = Join-Path $PSScriptRoot 'build'
$NodeName = "node-$NodeVersion-win-x64"
$NodeZip = Join-Path $Build "$NodeName.zip"
$NodeFull = Join-Path $Build $NodeName       # zip 을 푼 것(npm 포함) — 서버를 받을 때만 쓴다
$NodeOut = Join-Path $Build 'node'           # 설치 파일에 들어갈 것(node.exe + 서버)
$NpmWork = Join-Path $Build 'npm-work'
$ServerJs = Join-Path $NodeOut 'node_modules\@modelcontextprotocol\server-filesystem\dist\index.js'

function Step($text) { Write-Host "== $text" }
function Check-Exit($what) { if ($LASTEXITCODE -ne 0) { throw "$what 실패 (종료 코드 $LASTEXITCODE)" } }

$m = [regex]::Match((Get-Content (Join-Path $Repo 'pyproject.toml') -Raw -Encoding UTF8), '(?m)^version\s*=\s*"([^"]+)"')
if (-not $m.Success) { throw 'pyproject.toml 에서 version 을 찾지 못했습니다.' }
$Version = $m.Groups[1].Value
Step "LectureNote Agent $Version 빌드"
New-Item -ItemType Directory -Force $Build | Out-Null

# ── 1) 휴대용 Node.js ───────────────────────────────────────
Step "1/4 휴대용 Node.js $NodeVersion"
if (-not (Test-Path $NodeZip)) {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing "https://nodejs.org/dist/$NodeVersion/$NodeName.zip" -OutFile $NodeZip
}
$hash = (Get-FileHash $NodeZip -Algorithm SHA256).Hash.ToLower()
if ($hash -ne $NodeSha256) {
    throw "Node.js zip 의 SHA256 이 다릅니다. 받은 파일을 지우고 다시 해 보세요: $NodeZip`n  기대 $NodeSha256`n  실제 $hash"
}
if (-not (Test-Path (Join-Path $NodeFull 'npm.cmd'))) {
    if (Test-Path $NodeFull) { Remove-Item -Recurse -Force $NodeFull }
    Expand-Archive -Path $NodeZip -DestinationPath $Build
}
if (Test-Path $NodeOut) { Remove-Item -Recurse -Force $NodeOut }
New-Item -ItemType Directory -Force $NodeOut | Out-Null
Copy-Item (Join-Path $NodeFull 'node.exe'), (Join-Path $NodeFull 'LICENSE') $NodeOut

# ── 2) filesystem MCP 서버 ──────────────────────────────────
# 휴대용 Node 폴더에 바로 설치하면(npm install --prefix <그 폴더>) npm 이 그 폴더의 node_modules 를 정리하면서
# 자기 자신(npm)까지 지운다. 그래서 빈 폴더에 따로 설치한 뒤 node_modules 만 옮긴다.
Step "2/4 MCP 서버 $ServerPackage@$ServerVersion"
if (Test-Path $NpmWork) { Remove-Item -Recurse -Force $NpmWork }
New-Item -ItemType Directory -Force $NpmWork | Out-Null
$env:npm_config_cache = Join-Path $Build 'npm-cache'   # 사용자 계정의 npm 캐시를 건드리지 않는다
$env:npm_config_update_notifier = 'false'
# 서버와 그 아래 의존성의 판·무결성 해시는 installer\mcp-server\package-lock.json 에 고정돼 있다.
# npm ci 는 잠금 파일과 다르면 실패하고, --ignore-scripts 로 꾸러미의 설치 스크립트는 돌리지 않는다.
Copy-Item (Join-Path $PSScriptRoot 'mcp-server\package.json'), (Join-Path $PSScriptRoot 'mcp-server\package-lock.json') $NpmWork
& (Join-Path $NodeFull 'npm.cmd') ci --prefix $NpmWork --ignore-scripts --no-audit --no-fund --omit=dev
Check-Exit 'npm ci'
Copy-Item -Recurse (Join-Path $NpmWork 'node_modules') $NodeOut
if (-not (Test-Path $ServerJs)) { throw "MCP 서버 파일이 없습니다: $ServerJs" }

# ── 3) PyInstaller ──────────────────────────────────────────
Step '3/4 PyInstaller'
# PyInstaller 는 시스템 폴더(C:\Windows\System32 등)에서 부르면 멈춘다. 어디서 불러도 되게 저장소 폴더로 옮겨서 돌린다.
Push-Location $Repo
try {
    & $Python -m PyInstaller --noconfirm --clean `
        --distpath (Join-Path $Repo 'dist') --workpath (Join-Path $Build 'pyinstaller') `
        (Join-Path $PSScriptRoot 'lecture_note_agent.spec')
    Check-Exit 'PyInstaller'
} finally { Pop-Location }
$Exe = Join-Path $Repo 'dist\LectureNoteAgent\LectureNoteAgent.exe'
if (-not (Test-Path $Exe)) { throw "실행 파일이 만들어지지 않았습니다: $Exe" }

# ── 4) Inno Setup ───────────────────────────────────────────
Step '4/4 Inno Setup'
$Iscc = @(
    (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    throw "Inno Setup 6 (ISCC.exe)을 찾지 못했습니다. https://jrsoftware.org/isdl.php 에서 설치한 뒤 다시 실행하세요. (dist\LectureNoteAgent 폴더까지는 만들어졌습니다.)"
}
& $Iscc "/DAppVersion=$Version" (Join-Path $PSScriptRoot 'LectureNoteAgent.iss')
Check-Exit 'ISCC'

$Setup = Join-Path $PSScriptRoot "Output\LectureNoteAgent-Setup-$Version.exe"
Step ("끝: $Setup ({0:N1} MB)" -f ((Get-Item $Setup).Length / 1MB))
