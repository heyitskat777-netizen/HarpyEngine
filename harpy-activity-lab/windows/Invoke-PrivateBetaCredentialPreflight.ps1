# Explicit owner-side native startup preflight; no task, listener or registrations.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('ReadOnlyRegistration')][string]$Mode,
    [Parameter(Mandatory)][string]$BetaRoot,
    [Parameter(Mandatory)][string]$PrivateProfile,
    [Parameter(Mandatory)][string]$OwnerReferences,
    [Parameter(Mandatory)][string]$Python
)
$ErrorActionPreference = 'Stop'
try {
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    function Require-Canonical([string]$Path, [bool]$Directory) {
        if (![IO.Path]::IsPathRooted($Path) -or $Path -cne [IO.Path]::GetFullPath($Path) -or
            $Path -notmatch '^[a-zA-Z]:\\' -or $Path.Substring(2).Contains(':')) {throw 'Scope'}
        $item=Get-Item -LiteralPath $Path
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            [bool]$item.PSIsContainer -ne $Directory) {throw 'Scope'}
        for($parent = Split-Path -Parent $Path; $parent; $parent = Split-Path -Parent $parent) {
            if ((Get-Item -LiteralPath $parent).Attributes -band [IO.FileAttributes]::ReparsePoint) {throw 'Scope'}
        }
        return $item.FullName
    }
    function Require-Local([string]$Path,[bool]$Directory=$false) {
        $result=Require-Canonical $Path $Directory
        if (!$result.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase)) {throw 'Scope'}
        return $result
    }
    function Require-Owner([string]$Path) {
        $a=Get-Acl -LiteralPath $Path
        $rules=@($a.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
        if ($a.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne $sid -or
            $rules.Count -ne 1 -or $rules[0].IdentityReference.Value -cne $sid -or
            $rules[0].AccessControlType -ne 'Allow') {throw 'Scope'}
    }
    function Read-LocalObject([string]$Path) {
        if ((Get-Item -LiteralPath $Path).Length -gt 1800) {throw 'Scope'}
        return Get-Content -LiteralPath $Path -Raw | ConvertFrom-Json
    }
    $root=Require-Canonical $BetaRoot $true
    $profile=Require-Local $PrivateProfile
    $references=Require-Local $OwnerReferences
    $pythonPath=Require-Canonical $Python $false
    if ((Split-Path -Leaf $pythonPath) -ine 'python.exe') {throw 'Scope'}
    Require-Owner $profile
    Require-Owner $references
    $values=Read-LocalObject $profile
    $refs=Read-LocalObject $references
    $names=@('oauth_reference','bot_reference','oauth_owner_receipt','bot_owner_receipt',
             'runtime_receipt','application_receipt','registration_receipt')
    $seen=@($profile,$references)
    if (@($refs.PSObject.Properties).Count -ne $names.Count) {throw 'Scope'}
    foreach($name in $names) {
        if ($refs.$name -isnot [string]) {throw 'Scope'}
        $local=Require-Local $refs.$name
        if ($seen -contains $local) {throw 'Scope'}
        $seen+=$local
        if ($name.EndsWith('_reference')) {Require-Owner $local}
        if ($name.EndsWith('_owner_receipt')) {
            if ((Get-Item -LiteralPath $local).Length -gt 512 -or
                (Get-Content -LiteralPath $local -Raw).Trim() -cne $sid){throw 'Scope'}
        }
    }
    $edge=Require-Local $values.edge $true
    if ($values.deployment -cne 'private-beta' -or
        $values.machine -cne [Environment]::MachineName.ToUpperInvariant()) {throw 'Scope'}
    foreach($name in $values.paths.permit,$values.paths.edge_lock) {
        if ($name -isnot [string] -or $name -cnotmatch '^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}(?:\.[a-zA-Z0-9]{1,12})?$') {throw 'Scope'}
    }
    if ((Test-Path -LiteralPath (Join-Path (Split-Path -Parent $profile) $values.paths.permit)) -or
        (Test-Path -LiteralPath (Join-Path $edge $values.paths.edge_lock))) {throw 'Scope'}
    $entry=Join-Path (Split-Path -Parent $PSScriptRoot) 'activity_private_beta_preflight.py'
    $p=New-Object Diagnostics.ProcessStartInfo
    $p.FileName=$pythonPath
    $p.Arguments='-I -S -B "{0}" --approved-readback --beta-root "{1}" --profile "{2}" --owner-references "{3}"' -f $entry,$root,$profile,$references
    $p.WorkingDirectory=$root
    $p.UseShellExecute=$false
    $p.CreateNoWindow=$true
    $p.RedirectStandardOutput=$true
    $p.RedirectStandardError=$true
    $p.EnvironmentVariables.Clear()
    foreach($k in 'SYSTEMROOT','WINDIR','COMSPEC','SYSTEMDRIVE','TEMP','TMP'){
        $v=[Environment]::GetEnvironmentVariable($k)
        if($v){$p.EnvironmentVariables[$k]=$v}
    }
    $q=[Diagnostics.Process]::Start($p)
    $out=$q.StandardOutput.ReadToEndAsync()
    $null=$q.StandardError.ReadToEndAsync()
    if(!$q.WaitForExit(55000)){$q.Kill();throw 'Bound'}
    $answer=$out.GetAwaiter().GetResult().Trim()
    if ($answer -cnotmatch '^(PASS|PRIVATE_PREFLIGHT_REFUSED|OAUTH_REFERENCE_REFUSED|BOT_REFERENCE_REFUSED|PRIVATE_METADATA_REFUSED)$'){throw 'Output'}
    Write-Output $answer
    exit $q.ExitCode
} catch {
    Write-Output 'PRIVATE_PREFLIGHT_REFUSED'
    exit 1
}