# Only the disposable GitHub-hosted Windows job may register this test task.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Register','Start','ProbeStop','Cleanup')][string]$Operation,
    [Parameter(Mandatory)][string]$Control
)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or !$env:RUNNER_TEMP) {
    throw 'Use this test only on the disposable Windows runner.'
}
$temporary = (Resolve-Path -LiteralPath $env:RUNNER_TEMP).Path.TrimEnd('\')
$controlPath = (Resolve-Path -LiteralPath $Control).Path
if (!$controlPath.StartsWith("$temporary\", [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use a separate private test directory under the runner temporary path.'
}
$bridge = Join-Path $controlPath 'WindowsActivityTask.ps1'
. $bridge -Mode Inspect -LibraryOnly
$script:Configuration = Read-HostConfiguration

if ($Operation -eq 'Register') {
    if ((Get-ScheduledTask -TaskName $script:ServiceTask -TaskPath '\' -ErrorAction SilentlyContinue) -or
        (Read-Listener)) {
        throw 'This disposable VM already has a task or listener using the test identity.'
    }
    $account = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $secure = [System.Security.SecureString]::new()
    foreach ($character in 'synthetic-rehearsal-only'.ToCharArray()) { $secure.AppendChar($character) }
    $secure.MakeReadOnly()
    [pscredential]::new($account, $secure) |
        Export-Clixml -LiteralPath (Join-Path $controlPath 'fixture-credentials.clixml')
    $actionArgs = @{
        Execute = $script:ExpectedPowerShell
        Argument = $script:ExpectedArguments
        WorkingDirectory = $script:Configuration.app_root
    }
    $taskArgs = @{
        TaskName = $script:ServiceTask
        TaskPath = '\'
        Action = New-ScheduledTaskAction @actionArgs
        Principal = New-ScheduledTaskPrincipal -UserId $account -LogonType Interactive
        Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew
    }
    $null = Register-ScheduledTask @taskArgs
    $task = Read-ActivityTask
    Assert-ExpectedAction $task
    if ($task.Principal.LogonType -ne 'Interactive') { throw 'Expected the test interactive account.' }
    return
}

$task = Read-ActivityTask
Assert-ExpectedAction $task
if ($Operation -eq 'Start') {
    Start-ScheduledTask -InputObject $task
    return
}

$listener = Read-Listener
if ($listener) {
    $state = Invoke-TaskBridge 'task-state'
    if ($listener.OwningProcess -ne $state.pid) { throw 'Unexpected test listener owner.' }
    $entry = Get-ReleaseEntrypoint $state.sha
    $process = Read-ActivityProcess $state.pid $entry
    if ($task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
    Start-Sleep -Milliseconds 400
    $remaining = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $state.pid)
    $leftChild = [bool]($remaining -and $remaining.CreationDate -eq $process.CreationDate)
    Wait-ActivityStopped $state.pid $entry $process.CreationDate
    @{scheduler_left_child=$leftChild; listener_stopped=$true; previous_pid=[int]$state.pid} |
        ConvertTo-Json -Compress
} elseif ($Operation -eq 'ProbeStop') {
    throw 'The test Activity listener is missing.'
} elseif ($task.State -eq 'Running') {
    Stop-ScheduledTask -InputObject $task
}
if ($Operation -eq 'Cleanup') { Unregister-ScheduledTask -InputObject $task -Confirm:$false }
