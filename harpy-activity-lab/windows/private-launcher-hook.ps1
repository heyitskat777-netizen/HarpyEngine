# Review fragment for a disposable COPY of the existing private start-unattended.ps1.
# Insert immediately after the original assignment of $launcher, before any
# settings are read. Keep the copy beside the original so $PSScriptRoot resolves
# the same runtime. Do not dot-source this fragment or change the running task.
if ($env:HARPY_ACTIVITY_RELEASE_ROOT) {
    if ($PSCmdlet.ParameterSetName -ne 'Start' -or $P2Trial -or !$env:HARPY_ACTIVITY_GATE -or
        $env:HARPY_ACTIVITY_BUILD_SHA -cnotmatch '^[0-9a-f]{40}$') {
        throw 'The verified launcher starts only the ordinary role-bound Activity.'
    }
    $release = (Resolve-Path -LiteralPath $env:HARPY_ACTIVITY_RELEASE_ROOT).ProviderPath
    $engine = (Resolve-Path -LiteralPath $env:HARPY_ACTIVITY_ENGINE_ROOT).ProviderPath
    $runtimePath = (Resolve-Path -LiteralPath $env:HARPY_ACTIVITY_RUNTIME_ROOT).ProviderPath
    if ($release -ine $engine -or $runtimePath -ine (Resolve-Path -LiteralPath $runtime).ProviderPath) {
        throw 'The reviewed engine and preserved Activity runtime do not match.'
    }
    $launcher = Join-Path $release 'harpy-activity-lab\mission_lab.py'
}
