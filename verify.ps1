[CmdletBinding()]
param([string]$Image="skill-eval:local")
$ErrorActionPreference="Stop"
$common = @("run","--rm","--pull","never","--network","none","--init","--read-only",
            "--cap-drop","ALL","--security-opt","no-new-privileges","--user","1000:1000",
            "--tmpfs","/home/worker:uid=1000,gid=1000,exec","--tmpfs","/work:uid=1000,gid=1000,exec",
            "--tmpfs","/tmp:uid=1000,gid=1000,exec","-e","EVAL_CONTAINER=yes","-e","PYTHONPATH=/pkg",
            "--mount","type=bind,src=$PSScriptRoot\skill_eval,dst=/pkg/skill_eval,readonly",
            "--mount","type=bind,src=$PSScriptRoot\tests,dst=/pkg/tests,readonly",
            "--mount","type=bind,src=$PSScriptRoot\examples,dst=/pkg/examples,readonly")
& docker @common -w /pkg $Image python3 -m unittest discover -s tests -q
if ($LASTEXITCODE -ne 0) {throw 'unit test failure'}
foreach ($script in 'offline_codex','offline_codex_child','offline_claude','offline_gemini') {
    & docker @common $Image python3 "/pkg/tests/$script.py"
    if ($LASTEXITCODE -ne 0) { throw "$script failure" }
}
