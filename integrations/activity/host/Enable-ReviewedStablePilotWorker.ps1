# Dot-source this reviewed helper from the pinned private launcher.
function Enable-ReviewedStablePilotWorker {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory=$true)][string]$ExpectedVerifierSha256,
        [Parameter(Mandatory=$true)][string]$VerifiedPilotApiKey
    )
    $ErrorActionPreference = 'Stop'
    $sha = $env:HARPY_ACTIVITY_BUILD_SHA
    $release = $env:HARPY_ACTIVITY_RELEASE_ROOT
    $gate = $env:HARPY_ACTIVITY_GATE
    if ($sha -cnotmatch '^[0-9a-f]{40}$' -or !$release -or !$gate -or
        (Split-Path -Leaf $gate) -cne 'maintenance.sqlite3') {
        throw 'Stable Pilot activation requires an exact guarded launch.'
    }
    $control = (Resolve-Path -LiteralPath (Split-Path -Parent $gate)).ProviderPath
    $verifier = Join-Path $control 'pilot_release_contract.py'
    $cfg = Get-Content -LiteralPath (Join-Path $control 'host.json') -Raw | ConvertFrom-Json
    if ($ExpectedVerifierSha256 -cnotmatch '^[0-9a-f]{64}$' -or
        (Get-FileHash -LiteralPath $verifier).Hash.ToLowerInvariant() -cne $ExpectedVerifierSha256) {
        throw 'The host Pilot verifier pin changed.'
    }
    # The controller interpreter and this helper are already qualified and pinned by
    # the host. Never use the candidate's interpreter to validate release identity.
    & $cfg.python -I -B $verifier --control $control --release $release --sha $sha
    if ($LASTEXITCODE -ne 0) { throw 'The selected build did not pass the host Pilot verifier.' }
    $path = Join-Path $control 'live-pilot-enrollment-stable.json'
    [byte[]]$bytes = [IO.File]::ReadAllBytes($path)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $observed = ([BitConverter]::ToString($hash.ComputeHash($bytes))).Replace('-','').ToLowerInvariant() }
    finally { $hash.Dispose() }
    if ($observed -cne $cfg.guarded_updater.stable_pilot_launch.enrollment_sha256) {
        throw 'The private Pilot enrollment changed.'
    }
    $row = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    $activation = [ordered]@{
        HARPY_ACTIVITY_LIVE_SOL_PROJECT = $row.project
        HARPY_ACTIVITY_LIVE_SOL_CAMPAIGN = $row.campaign
        HARPY_ACTIVITY_LIVE_SOL_PILOTS = ($row.pilots -join ',')
        HARPY_ACTIVITY_LIVE_SOL_API_KEY = $VerifiedPilotApiKey
        HARPY_ACTIVITY_REQUIRE_AUTHENTICATED_LAUNCH = '1'
    }
    $inherited = [Environment]::GetEnvironmentVariables('Process')
    foreach ($name in @($activation.Keys) + @(
        'HARPY_ACTIVITY_LIVE_SOL_DAILY_ATTEMPTS', 'HARPY_ACTIVITY_HANDLER_SOL_CONFIG',
        'HARPY_ACTIVITY_HANDLER_SOL_API_KEY'
    )) {
        if ($inherited.Contains($name)) { throw 'Unexpected inherited deployment activation.' }
    }
    foreach ($name in $activation.Keys) {
        [Environment]::SetEnvironmentVariable($name, $activation[$name], 'Process')
    }
    $activation.Clear()
    return '--pilot-worker'
}
