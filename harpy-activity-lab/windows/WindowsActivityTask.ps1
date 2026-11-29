# Bridge to the existing Activity service task. No registration and no token handling here.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('Inspect', 'Run', 'Start', 'Stop')]
    [string]$Mode,
    [switch]$LibraryOnly
)

$ErrorActionPreference = 'Stop'
$script:ControlPath = $PSScriptRoot
$script:ServiceTask = 'HarpyEngine Activity Lab'
$script:TaskPath = '\'
$script:ExpectedPowerShell = Join-Path $env:windir 'System32\WindowsPowerShell\v1.0\powershell.exe'
$script:ExpectedArguments = '-NoProfile -NonInteractive -WindowStyle Hidden' +
    ' -ExecutionPolicy RemoteSigned -File "' + $PSCommandPath + '" -Mode Run'

function Read-HostConfiguration {
    $configuration = Get-Content -LiteralPath (Join-Path $script:ControlPath 'host.json') -Raw |
        ConvertFrom-Json
    if ($configuration.activity_port -ne 8799) { throw 'The installed Activity port must be 8799.' }
    $configuration
}

function Invoke-TaskBridge([string]$Operation) {
    $updater = Join-Path $script:ControlPath 'activity_updater.py'
    $answer = & $script:Configuration.python -B $updater --control $script:ControlPath $Operation
    if ($LASTEXITCODE -ne 0) { throw 'The private Activity task bridge rejected the operation.' }
    ($answer | Out-String) | ConvertFrom-Json
}

function Read-ActivityTask {
    Get-ScheduledTask -TaskName $script:ServiceTask -TaskPath $script:TaskPath
}

function Test-ExpectedAction($Task) {
    $actions = @($Task.Actions)
    return $actions.Count -eq 1 -and $actions[0].Execute -ieq $script:ExpectedPowerShell -and
        $actions[0].Arguments -ceq $script:ExpectedArguments -and
        $actions[0].WorkingDirectory -ieq $script:Configuration.app_root
}

function Assert-ExpectedAction($Task) {
    if (!(Test-ExpectedAction $Task)) {
        throw 'The existing Activity task does not use the reviewed release launcher.'
    }
}

function Read-Listener {
    $result = @(Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $_.LocalAddress -eq '127.0.0.1' -and $_.LocalPort -eq 8799 })
    if ($result.Count -gt 1) { throw 'Cannot identify a unique Activity listener.' }
    if ($result.Count -eq 1) { return $result[0] }
}

function Get-ReleaseEntrypoint([string]$Sha) {
    if ($Sha -cnotmatch '^[0-9a-f]{40}$') { throw 'The Activity release identity is invalid.' }
    Join-Path (Join-Path $script:Configuration.releases $Sha) 'harpy-activity-lab\mission_lab.py'
}

function Test-ActivityProcess($Process, [string]$Entrypoint) {
    if (!$Process -or $Process.Name -notmatch '^python(w)?\.exe$' -or !$Process.CreationDate) {
        return $false
    }
    $entry = [regex]::Escape($Entrypoint)
    return $Process.CommandLine -match ('(?:^|\s)(?:"' + $entry + '"|' + $entry + ')(?:\s|$)') -and
        $Process.CommandLine -match '(?:^|\s)--port\s+8799(?:\s|$)' -and
        $Process.CommandLine -match '(?:^|\s)--bound-roster(?:\s|$)'
}

function Read-ActivityProcess([int]$ProcessId, [string]$Entrypoint) {
    $process = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $ProcessId)
    if (!(Test-ActivityProcess $process $Entrypoint)) {
        throw 'The process does not match the exact Activity entry point and port.'
    }
    $process
}

function Wait-ActivityStopped([int]$ExpectedId, [string]$Entrypoint, $Created) {
    $limit = [Diagnostics.Stopwatch]::StartNew()
    do {
        $active = Read-Listener
        $remaining = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $ExpectedId)
        if ($remaining) {
            if ($remaining.CreationDate -ne $Created -or !(Test-ActivityProcess $remaining $Entrypoint)) {
                throw 'The expected Python identity changed. No process was terminated.'
            }
            # The launcher task can exit without reaping its Python child.
            $held = Get-Process -Id $ExpectedId -ErrorAction SilentlyContinue
            if ($held) {
                try {
                    $null = $held.Handle
                    if ($held.StartTime.ToUniversalTime() -ne $Created.ToUniversalTime()) {
                        # Win32_Process has microsecond precision, System.Diagnostics may not.
                        $difference = ($held.StartTime.ToUniversalTime() -
                            $Created.ToUniversalTime()).Duration()
                        if ($difference.TotalMilliseconds -ge 1) {
                            throw 'The Activity PID was reused.'
                        }
                    }
                    if (!$held.HasExited) { $held.Kill() }
                } finally {
                    $held.Dispose()
                }
            }
        }
        if ($active -and $active.OwningProcess -ne $ExpectedId) {
            throw 'A different listener appeared. No other process will be stopped.'
        }
        if (!$active -and !$remaining -and (Read-ActivityTask).State -ne 'Running') { return }
        Start-Sleep -Milliseconds 200
    } while ($limit.Elapsed.TotalSeconds -lt 40)
    throw 'The expected Activity shutdown could not be proved.'
}

function Start-ExpectedActivity($Task) {
    Assert-ExpectedAction $Task
    if ($Task.State -ne 'Ready' -or (Read-Listener)) { throw 'Activity shutdown is not confirmed.' }
    $intent = Invoke-TaskBridge 'task-prepare'
    $entry = Get-ReleaseEntrypoint $intent.sha
    Start-ScheduledTask -InputObject $Task
    $limit = [Diagnostics.Stopwatch]::StartNew()
    do {
        $state = Invoke-TaskBridge 'task-state'
        $listener = Read-Listener
        if ($listener) {
            $process = Read-ActivityProcess $listener.OwningProcess $entry
            if ($state.pid -eq $process.ProcessId -and $state.sha -ceq $intent.sha -and
                $state.epoch -cne $intent.previous_epoch -and
                $state.reservation -ceq $intent.reservation) {
                # Return ownership first. The updater independently waits for health.
                [pscustomobject]@{pid = [int]$process.ProcessId} | ConvertTo-Json -Compress
                return
            }
        }
        Start-Sleep -Milliseconds 200
    } while ($limit.Elapsed.TotalSeconds -lt 35)
    $null = Invoke-TaskBridge 'task-cancel'
    $children = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" |
        Where-Object { Test-ActivityProcess $_ $entry })
    if (!$children.Count -and !(Read-Listener) -and (Read-ActivityTask).State -eq 'Ready') {
        # A scheduler retry cannot use the cancelled, one-shot launch intent.
        '{"started":false}'
        return
    }
    throw 'Cannot prove which process the candidate task started. Keep maintenance closed.'
}

function Stop-ExpectedActivity($Task) {
    try {
        Assert-ExpectedAction $Task
        $expected = $env:HARPY_ACTIVITY_EXPECT_PID
        $state = Invoke-TaskBridge 'task-stop-proof'
        $listener = Read-Listener
        if ($expected -notmatch '^[1-9][0-9]*$' -or !$state.reservation -or
            [int]$expected -ne $state.pid -or ($listener -and $listener.OwningProcess -ne [int]$expected)) {
            throw 'The service and its verified reservation could not be proved.'
        }
        $entry = Get-ReleaseEntrypoint $state.sha
        $process = Read-ActivityProcess ([int]$expected) $entry
    } catch {
        # The updater can safely defer only when no stop has been attempted.
        '{"stopped":false}'
        return
    }
    if ($Task.State -eq 'Running') { Stop-ScheduledTask -InputObject $Task }
    Wait-ActivityStopped ([int]$expected) $entry $process.CreationDate
}

function Invoke-ActivityTask {
    $plan = Invoke-TaskBridge 'task-claim'
    $env:HARPY_ACTIVITY_BUILD_SHA = $plan.sha
    $env:HARPY_ACTIVITY_GATE = $plan.gate
    $env:HARPY_ACTIVITY_RELEASE_ROOT = $plan.release
    $env:HARPY_ACTIVITY_ENGINE_ROOT = $plan.release
    $env:HARPY_ACTIVITY_RUNTIME_ROOT = $plan.runtime
    $env:PYTHONDONTWRITEBYTECODE = '1'
    Remove-Item Env:HARPY_ACTIVITY_RESERVATION -ErrorAction SilentlyContinue
    if ($plan.reservation) { $env:HARPY_ACTIVITY_RESERVATION = $plan.reservation }
    & $plan.launcher
    exit $LASTEXITCODE
}

if (!$LibraryOnly) {
    $script:Configuration = Read-HostConfiguration
    $task = Read-ActivityTask
    switch ($Mode) {
        'Inspect' {
            [pscustomobject]@{
                task_state = [string]$task.State
                action_matches = [bool](Test-ExpectedAction $task)
                listener_pid = (Read-Listener).OwningProcess
            } | ConvertTo-Json -Compress
        }
        'Run' { Assert-ExpectedAction $task; Invoke-ActivityTask }
        'Start' { Start-ExpectedActivity $task }
        'Stop' { Stop-ExpectedActivity $task }
    }
}
