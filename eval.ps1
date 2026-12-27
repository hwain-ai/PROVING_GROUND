$ErrorActionPreference = 'Stop'
$python = Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
    Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
    Select-Object -First 1 -ExpandProperty Source
if (-not $python) {
    $python = (Get-Command py.exe -CommandType Application -ErrorAction Stop).Source
}
Push-Location -LiteralPath $PSScriptRoot
try {
    & $python -X utf8 -m skill_eval @args
    if ($LASTEXITCODE -ne 0) { throw "skill-eval exit $LASTEXITCODE" }
} finally { Pop-Location }
