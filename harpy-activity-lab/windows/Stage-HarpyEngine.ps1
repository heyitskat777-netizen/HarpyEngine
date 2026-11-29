# Candidate replacement for the existing three-hour task. No task registration here.
[CmdletBinding()]
param(
    [switch]$LibraryOnly,
    [switch]$CheckOnly,
    [switch]$ApplyVerifiedMain
)

$ErrorActionPreference = 'Stop'
$script:ControlPath = $PSScriptRoot

function Invoke-VerifiedStage([string]$Operation) {
    $configuration = Get-Content -LiteralPath (Join-Path $script:ControlPath 'host.json') -Raw |
        ConvertFrom-Json
    $updater = Join-Path $script:ControlPath 'activity_updater.py'
    $result = & $configuration.python -B $updater --control $script:ControlPath $Operation
    if ($LASTEXITCODE -ne 0) { throw 'The verified release check failed. Review local task output.' }
    ($result | Out-String) | ConvertFrom-Json
}

function Save-StageStatus($Result) {
    $temporary = Join-Path $script:ControlPath ('status.' + [guid]::NewGuid().ToString('N') + '.tmp')
    $target = Join-Path $script:ControlPath 'status.json'
    try {
        [IO.File]::WriteAllText($temporary, ($Result | ConvertTo-Json -Depth 4))
        if ([IO.File]::Exists($target)) { [IO.File]::Replace($temporary, $target, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $target) }
    } finally {
        if (Test-Path -LiteralPath $temporary -PathType Leaf) {
            Remove-Item -LiteralPath $temporary
        }
    }
}

if (!$LibraryOnly) {
    if ($CheckOnly -and $ApplyVerifiedMain) { throw 'CheckOnly cannot be combined with apply.' }
    $mutex = New-Object Threading.Mutex($false, 'Local\HarpyEngineActivityStageV1')
    $held = $false
    $mode = if ($ApplyVerifiedMain) { 'guarded-apply' } else { 'stage-only' }
    $operation = if ($CheckOnly) { 'check' } elseif ($ApplyVerifiedMain) {
        'apply-verified-main'
    } else { 'stage' }
    try {
        try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
        if (!$held) { return }
        $evidence = Invoke-VerifiedStage $operation
        $status = [ordered]@{
            checked_at = [datetime]::UtcNow.ToString('o')
            mode = $mode
            state = $evidence.state
            main_sha = $evidence.main_sha
        }
        if (!$CheckOnly) { Save-StageStatus $status }
        $status | ConvertTo-Json -Compress
    } catch {
        if (!$CheckOnly) {
            Save-StageStatus @{
                checked_at = [datetime]::UtcNow.ToString('o')
                mode = $mode
                state = 'check-failed'
            }
        }
        throw
    } finally {
        if ($held) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
