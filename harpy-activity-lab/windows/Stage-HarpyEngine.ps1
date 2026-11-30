# Candidate replacement for the existing three-hour task. No task registration here.
[CmdletBinding()]
param(
    [switch]$LibraryOnly,
    [switch]$CheckOnly,
    [switch]$ApplyVerifiedMain,
    [switch]$ResumeQueue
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

function Start-LocalQueueWatcher {
    if (!(Test-Path -LiteralPath (Join-Path $script:ControlPath 'enable-auto-apply') -PathType Leaf)) {
        return
    }
    $configuration = Get-Content -LiteralPath (Join-Path $script:ControlPath 'host.json') -Raw |
        ConvertFrom-Json
    $updater = Join-Path $script:ControlPath 'activity_updater.py'
    $arguments = '-B "' + $updater + '" --control "' + $script:ControlPath + '" watch-queue'
    # A separate private process, not another scheduled task or release poll.
    # Its host-local lock makes simultaneous resume requests harmless.
    Start-Process -FilePath $configuration.python -ArgumentList $arguments `
        -WorkingDirectory $script:ControlPath -WindowStyle Hidden
}

if (!$LibraryOnly) {
    if (($CheckOnly -and ($ApplyVerifiedMain -or $ResumeQueue)) -or
        ($ResumeQueue -and $ApplyVerifiedMain)) { throw 'Choose one updater operation.' }
    if ($ResumeQueue) {
        Start-LocalQueueWatcher
        return
    }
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
        if ($ApplyVerifiedMain) { Start-LocalQueueWatcher }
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
