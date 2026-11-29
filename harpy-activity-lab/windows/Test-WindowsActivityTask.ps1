# Offline contract checks. The Windows cmdlets below are mocks and use no real task.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Python)

$ErrorActionPreference = 'Stop'
$tempParent = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName.TrimEnd([IO.Path]::DirectorySeparatorChar)
$root = Join-Path $tempParent ('harpy-task-test-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $root
$savedWindowsDirectory = $env:windir
$savedExpectedPid = $env:HARPY_ACTIVITY_EXPECT_PID
function Check([bool]$Condition, [string]$Note) {
    if (!$Condition) { throw $Note }
}
function Throws([scriptblock]$Call, [string]$Message) {
    try { & $Call; throw 'Operation unexpectedly accepted.' }
    catch {
        if ($_.Exception.Message -notlike "*$Message*") { throw }
    }
}

try {
    if (!$env:windir) { $env:windir = $root }
    Copy-Item (Join-Path $PSScriptRoot 'Stage-HarpyEngine.ps1') $root
    Copy-Item (Join-Path $PSScriptRoot 'WindowsActivityTask.ps1') $root
    @{python = $Python; activity_port = 8799} | ConvertTo-Json |
        Set-Content -LiteralPath (Join-Path $root 'host.json') -Encoding UTF8
    @'
import json, sys
operation = sys.argv[-1]
state = {"check": "eligible-dry-run", "stage": "staged-not-applied"}[operation]
print(json.dumps({"state": state, "main_sha": "1" * 40}))
'@ | Set-Content -LiteralPath (Join-Path $root 'activity_updater.py') -Encoding UTF8
    $stage = Join-Path $root 'Stage-HarpyEngine.ps1'
    $status = Join-Path $root 'status.json'
    $dry = & $stage -CheckOnly | ConvertFrom-Json
    Check ($dry.state -eq 'eligible-dry-run' -and !(Test-Path -LiteralPath $status)) 'Check changed status.'
    $staged = & $stage | ConvertFrom-Json
    Check ($staged.mode -eq 'stage-only' -and $staged.state -eq 'staged-not-applied') 'Default is not staging.'
    & $stage | Out-Null  # Atomic replacement of existing status.
    Check ((Get-Content -LiteralPath $status -Raw | ConvertFrom-Json).mode -eq 'stage-only') 'Status was not saved.'

    . (Join-Path $root 'WindowsActivityTask.ps1') -Mode Inspect -LibraryOnly
    $sha = '1' * 40
    $script:Configuration = @{app_root = $root; releases = $root}
    $task = [pscustomobject]@{
        State = 'Ready'
        Actions = @([pscustomobject]@{
            Execute = $script:ExpectedPowerShell
            Arguments = $script:ExpectedArguments
            WorkingDirectory = $root
        })
    }
    $entry = Get-ReleaseEntrypoint $sha
    $script:fixtureProcess = [pscustomobject]@{
        Name = 'python.exe'; CreationDate = [datetime]::UtcNow; ProcessId = 321
        CommandLine = '"C:\synthetic cache\python.exe" -B "' + $entry +
            '" --discord --port 8799 --bound-roster --allow-dm'
    }
    Check (Test-ActivityProcess $script:fixtureProcess $entry) 'Python image may differ from virtualenv.'
    Check (!(Test-ActivityProcess $script:fixtureProcess ($entry + '.other'))) 'Inexact path was accepted.'
    $script:didStart = $false
    $script:didStop = $false
    $script:verifiedStop = $false
    $script:stopWaitFailure = $false
    $script:waitedForStop = $false
    $script:hasListener = $false
    function Start-ScheduledTask($InputObject) { $script:didStart = $true; $script:hasListener = $true }
    function Stop-ScheduledTask($InputObject) { $script:didStop = $true }
    function Read-Listener {
        if ($script:hasListener) { [pscustomobject]@{OwningProcess = 321} }
    }
    function Invoke-TaskBridge([string]$Operation) {
        switch ($Operation) {
            'task-prepare' { @{sha = $sha; reservation = 'same'; previous_epoch = 'old'} }
            'task-state' { @{sha = $sha; reservation = 'same'; epoch = 'new'; pid = 321} }
            'task-stop-proof' {
                if (!$script:verifiedStop) { throw 'No verified backup for the current attempt.' }
                @{sha = $sha; reservation = 'same'; epoch = 'new'; pid = 321}
            }
            default { throw 'Unexpected bridge call.' }
        }
    }
    function Read-ActivityProcess($ProcessId, $Entrypoint) {
        Check ($ProcessId -eq 321 -and $Entrypoint -eq $entry) 'Unexpected process lookup.'
        $script:fixtureProcess
    }
    function Wait-ActivityStopped($ExpectedId, $Entrypoint, $Created) {
        Check ($ExpectedId -eq 321 -and $Entrypoint -eq $entry -and
            $Created -eq $script:fixtureProcess.CreationDate) 'Wrong process teardown.'
        if ($script:stopWaitFailure) { throw 'Synthetic stop acknowledgement failed.' }
        $script:waitedForStop = $true
    }
    $task.Actions[0].Arguments = 'legacy unreviewed launcher'
    Throws { Start-ExpectedActivity $task } 'does not use the reviewed'
    Check (!$script:didStart) 'The old launcher was started.'
    $task.Actions[0].Arguments = $script:ExpectedArguments
    $started = Start-ExpectedActivity $task | ConvertFrom-Json
    Check ($script:didStart -and $started.pid -eq 321) 'The expected listener was not returned.'
    $task.State = 'Running'
    $env:HARPY_ACTIVITY_EXPECT_PID = '321'
    $rejected = Stop-ExpectedActivity $task | ConvertFrom-Json
    Check ($rejected.stopped -eq $false -and !$script:didStop) 'The service stopped without backup approval.'
    $script:verifiedStop = $true
    $env:HARPY_ACTIVITY_EXPECT_PID = '999'
    $rejected = Stop-ExpectedActivity $task | ConvertFrom-Json
    Check ($rejected.stopped -eq $false -and !$script:didStop) 'An unrelated process was stopped.'
    $env:HARPY_ACTIVITY_EXPECT_PID = '321'
    Stop-ExpectedActivity $task
    Check ($script:didStop -and $script:waitedForStop) 'Exact service stop was not verified.'
    $script:stopWaitFailure = $true
    Throws { Stop-ExpectedActivity $task } 'Synthetic stop acknowledgement failed'
    'Windows adapter contract passed with mocked tasks, processes and CI.'
} finally {
    $env:windir = $savedWindowsDirectory
    $env:HARPY_ACTIVITY_EXPECT_PID = $savedExpectedPid
    $scratch = Get-Item -LiteralPath $root
    if ($scratch.Parent.FullName -ine $tempParent -or
        $scratch.Name -notmatch '^harpy-task-test-[a-f0-9]{32}$' -or
        ($scratch.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The disposable task fixture path could not be verified for cleanup.'
    }
    Remove-Item -LiteralPath $scratch.FullName -Recurse -Force
}
