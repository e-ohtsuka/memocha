param([switch]$InstallHook)

$ErrorActionPreference = 'Stop'
# Python Install Manager のエイリアスを呼ばず、導入済みの実行ファイルを直接使う。
$candidate = $env:MEMOCHA_PYTHON
if (!$candidate) {
    $candidate = Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'
}
if (![IO.Path]::IsPathRooted($candidate) -or !(Test-Path -LiteralPath $candidate -PathType Leaf)) {
    throw 'Set MEMOCHA_PYTHON to the absolute path of an installed Python 3.14.5 executable.'
}
$python = (Resolve-Path -LiteralPath $candidate).Path
if ($python -match '[\\/]WindowsApps[\\/]' -or (Get-Item -LiteralPath $python).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Use an installed interpreter, not a WindowsApps alias or reparse point.'
}
& $python -I -c 'import sys; raise SystemExit(sys.version_info[:3] != (3, 14, 5))'
if ($LASTEXITCODE) { throw 'Python 3.14.5 is required.' }
if ($InstallHook) {
    $root = Split-Path -Parent $PSScriptRoot
    $existing = & git -C $root config --local --get core.hooksPath
    if ($LASTEXITCODE -eq 0 -and $existing -ne '.githooks') { throw 'Another Git hook is configured.' }
    & git -C $root config --local memocha.securityPython ($python -replace '\\','/')
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    & git -C $root config --local core.hooksPath .githooks
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    & git -C $root hook run pre-commit
    exit $LASTEXITCODE
}
& $python -X utf8 -B @args
exit $LASTEXITCODE
