# Dot-source from the private verified launcher, then wrap only the ordinary launch.
function Invoke-ActivityWithHandlerCredential {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Enrollment,
        [Parameter(Mandatory)][string]$ProtectedDirectory,
        [Parameter(Mandatory)][scriptblock]$Launch
    )

    $ErrorActionPreference = 'Stop'
    if (!$env:HARPY_ACTIVITY_GATE -or $env:HARPY_ACTIVITY_BUILD_SHA -cnotmatch '^[0-9a-f]{40}$' -or
        !$env:HARPY_ACTIVITY_RELEASE_ROOT) {
        throw 'Handler enrollment requires a verified ordinary Activity launch.'
    }

    $release = (Resolve-Path -LiteralPath $env:HARPY_ACTIVITY_RELEASE_ROOT).ProviderPath.TrimEnd(
        [IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    $config = Get-Item -LiteralPath $Enrollment
    $store = Get-Item -LiteralPath $ProtectedDirectory
    $reference = Get-Item -LiteralPath (Join-Path $store.FullName 'tlw-handler-sol.clixml')
    foreach ($item in @($config, $store, $reference)) {
        if ($item.FullName.StartsWith($release, [StringComparison]::OrdinalIgnoreCase) -or
            ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'Use private Handler enrollment files outside the verified release.'
        }
    }
    if ($config.PSIsContainer -or !$store.PSIsContainer -or $reference.PSIsContainer) {
        throw 'Use the private Handler enrollment file and protected credential directory.'
    }

    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try {
        $credential = Import-Clixml -LiteralPath $reference.FullName
        if ($credential -isnot [PSCredential] -or $credential.UserName -ine $identity.Name -or
            !$credential.Password.Length) {
            throw 'Use the dedicated Handler credential enrolled by this Activity service account.'
        }
        $priorConfig = $env:HARPY_ACTIVITY_HANDLER_SOL_CONFIG
        $priorKey = $env:HARPY_ACTIVITY_HANDLER_SOL_API_KEY
        try {
            $env:HARPY_ACTIVITY_HANDLER_SOL_CONFIG = $config.FullName
            $env:HARPY_ACTIVITY_HANDLER_SOL_API_KEY = $credential.GetNetworkCredential().Password
            & $Launch
        } finally {
            $env:HARPY_ACTIVITY_HANDLER_SOL_CONFIG = $priorConfig
            $env:HARPY_ACTIVITY_HANDLER_SOL_API_KEY = $priorKey
            $credential.Password.Dispose()
        }
    } finally {
        $identity.Dispose()
    }
}
