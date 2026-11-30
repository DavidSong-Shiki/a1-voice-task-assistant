<#
.SYNOPSIS
    Snapshot local private configuration into two verified copies.
.DESCRIPTION
    Calls config_backup.py without stopping or starting services. Protect backup ACLs before copying secrets and clean up only owned paths.
#>
# Windows PowerShell 5.1. Local only; does not stop or start services.
param([string]$BackupId)
$ErrorActionPreference = 'Stop'
$Utf8 = New-Object Text.UTF8Encoding($false)
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
$OutputEncoding = $Utf8
[Console]::OutputEncoding = $Utf8
$Python = 'C:\A1\web-venv\Scripts\python.exe'
$Tool = Join-Path $PSScriptRoot 'config_backup.py'
$LockPath = 'C:\A1\deploy\release.lock'
$LockToken = [Guid]::NewGuid().ToString('N')
$OwnLock = $false
$OwnFirst = $false
$OwnSecond = $false
$TempRoot = $null
$OwnTemp = $false
$First = $null
$Second = $null
$Failed = $false
$Complete = $false

# Reject reparse points in the target path and all existing ancestors.
function Assert-RealPath([string]$Path) {
    $probe = [IO.Path]::GetFullPath($Path)
    while ($probe) {
        if ((Test-Path -LiteralPath $probe) -and ((Get-Item -LiteralPath $probe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Reparse point refused' }
        $parent = [IO.Path]::GetDirectoryName($probe)
        if ($parent -eq $probe) { break }
        $probe = $parent
    }
}
# Build a protected directory ACL for SYSTEM and Administrators only.
function New-PrivateAcl {
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($sidText in @('S-1-5-18', 'S-1-5-32-544')) {
        $sid = New-Object Security.Principal.SecurityIdentifier($sidText)
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')
        $acl.AddAccessRule($rule)
    }
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    return $acl
}
# Verify the exact private directory owner and inheritable access rules.
function Test-PrivateAcl([string]$Path) {
    if (-not (Get-Item -LiteralPath $Path -Force).PSIsContainer) { throw 'Backup parent is not a directory' }
    $acl = Get-Acl -LiteralPath $Path
    if (-not $acl.AreAccessRulesProtected) { return $false }
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-32-544') { return $false }
    $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if ($rules.Count -ne 2) { return $false }
    foreach ($sidText in @('S-1-5-18', 'S-1-5-32-544')) {
        $matches = @($rules | Where-Object {
            $_.IdentityReference.Value -eq $sidText -and
            -not $_.IsInherited -and
            $_.AccessControlType -eq [Security.AccessControl.AccessControlType]::Allow -and
            $_.FileSystemRights -eq [Security.AccessControl.FileSystemRights]::FullControl -and
            $_.InheritanceFlags -eq ([Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [Security.AccessControl.InheritanceFlags]::ObjectInherit) -and
            $_.PropagationFlags -eq [Security.AccessControl.PropagationFlags]::None
        })
        if ($matches.Count -ne 1) { return $false }
    }
    return $true
}
# Replace directory and file ACLs throughout the verified backup tree.
function Protect-Backup([string]$Path) {
    Assert-RealPath $Path
    Set-Acl -LiteralPath $Path -AclObject (New-PrivateAcl)
    # Explicit ACLs on every child also remove any copied/old permissions.
    foreach ($entry in @(Get-ChildItem -LiteralPath $Path -Recurse -Force)) {
        Assert-RealPath $entry.FullName
        if ($entry.PSIsContainer) { Set-Acl -LiteralPath $entry.FullName -AclObject (New-PrivateAcl) }
        else {
            $acl = New-Object Security.AccessControl.FileSecurity
            $acl.SetAccessRuleProtection($true, $false)
            foreach ($sidText in @('S-1-5-18', 'S-1-5-32-544')) {
                $sid = New-Object Security.Principal.SecurityIdentifier($sidText)
                $rule = New-Object Security.AccessControl.FileSystemAccessRule($sid, 'FullControl', 'Allow')
                $acl.AddAccessRule($rule)
            }
            $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
            Set-Acl -LiteralPath $entry.FullName -AclObject $acl
        }
    }
}
# Run the configuration helper quietly and require both exit and JSON success.
function Invoke-ConfigTool([string[]]$Arguments) {
    $null = Get-Command -Name $Python -CommandType Application -ErrorAction Stop
    $ErrorActionPreference = 'Continue'
    $global:LASTEXITCODE = 1
    $output = & $Python $Tool @Arguments 2>$null
    $code = $global:LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($code -ne 0) { throw 'Configuration tool failed' }
    $result = ($output -join "`n") | ConvertFrom-Json
    if (-not $result.ok) { throw 'Configuration verification failed' }
    return $result
}
try {
    if ($BackupId -cnotmatch '\A[a-z0-9-]{3,40}\z') { throw 'Invalid backup ID' }
    $First = 'C:\A1\backups\config\' + $BackupId
    $Second = 'C:\A1\backups\config-second\' + $BackupId
    foreach ($path in @($LockPath, $First, $Second)) { Assert-RealPath $path }
    foreach ($parent in @([IO.Path]::GetDirectoryName($First), [IO.Path]::GetDirectoryName($Second))) {
        Assert-RealPath $parent
        if (-not (Test-Path -LiteralPath $parent)) { $null = [IO.Directory]::CreateDirectory($parent, (New-PrivateAcl)) }
        if (-not (Test-PrivateAcl $parent)) { Set-Acl -LiteralPath $parent -AclObject (New-PrivateAcl) }
        if (-not (Test-PrivateAcl $parent)) { throw 'Backup parent ACL verification failed' }
    }
    # Share the deployment lock so configuration snapshots cannot race a release.
    $stream = [IO.File]::Open($LockPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    $OwnLock = $true
    try {
        $bytes = $Utf8.GetBytes($LockToken)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush()
    } finally { $stream.Dispose() }
    if ((Test-Path -LiteralPath $First) -or (Test-Path -LiteralPath $Second)) { throw 'Backup ID already exists' }
    $TempRoot = 'C:\A1\backups\.config-export-' + [Guid]::NewGuid().ToString('N')
    if (Test-Path -LiteralPath $TempRoot) { throw 'Temporary path exists' }
    # Create the temporary export directory with private permissions before writing sensitive task XML.
    $null = [IO.Directory]::CreateDirectory($TempRoot, (New-PrivateAcl))
    $OwnTemp = $true
    $TaskRoot = Join-Path $TempRoot 'tasks'
    $null = [IO.Directory]::CreateDirectory($TaskRoot)
    foreach ($name in @('A1-ASR', 'A1-Web', 'A1-Sender', 'A1-DirRefresh', 'A1-Backup', 'A1-Caddy')) {
        $xml = Export-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction Stop
        if ([string]::IsNullOrWhiteSpace($xml)) { throw 'Task export empty' }
        # Export-ScheduledTask may declare UTF-16. Serialize consistently as UTF-8.
        $document = New-Object Xml.XmlDocument
        $document.LoadXml($xml)
        $settings = New-Object Xml.XmlWriterSettings
        $settings.Encoding = $Utf8
        $writer = [Xml.XmlWriter]::Create((Join-Path $TaskRoot ($name + '.xml')), $settings)
        try { $document.Save($writer) } finally { $writer.Dispose() }
    }
    $spec = @(
        @{src='C:\A1\private'; dest='private'},
        @{src='C:\A1\asr\token.txt'; dest='asr/token.txt'},
        @{src='C:\A1\deploy'; dest='deploy'; exclude=@('step*/', '*.tar.gz', 'release.lock')},
        @{src='C:\A1\caddy\data'; dest='caddy/data'},
        @{src=$TaskRoot; dest='tasks'}
    )
    Assert-RealPath 'C:\A1\caddy'
    $caddyFiles = @(Get-ChildItem -LiteralPath 'C:\A1\caddy' -Filter 'Caddyfile*' -Force -File)
    if ($caddyFiles.Count -eq 0) { throw 'Caddy configuration missing' }
    foreach ($file in $caddyFiles) { $spec += @{src=$file.FullName; dest=('caddy/' + $file.Name)} }
    $SpecPath = Join-Path $TempRoot 'spec.json'
    [IO.File]::WriteAllText($SpecPath, (ConvertTo-Json -InputObject $spec -Depth 10), $Utf8)
    $summary = Invoke-ConfigTool -Arguments @('snapshot', '--spec', $SpecPath, '--out', $First)
    $OwnFirst = $true
    $null = Invoke-ConfigTool -Arguments @('copy-verify', '--src', $First, '--dst', $Second)
    $OwnSecond = $true
    $null = Invoke-ConfigTool -Arguments @('verify', '--root', $First)
    $null = Invoke-ConfigTool -Arguments @('verify', '--root', $Second)
    Protect-Backup $First
    Protect-Backup $Second
    $Complete = $true
} catch {
    $Failed = $true
    # Do not print ErrorRecord: external tools can include private contents.
    Write-Host 'CONFIG_BACKUP_FAILED'
} finally {
    if (-not $Complete) {
        foreach ($ownedPath in @($(if ($OwnSecond) { $Second }), $(if ($OwnFirst) { $First }))) {
            if ($ownedPath) {
                try { Assert-RealPath $ownedPath; Remove-Item -LiteralPath $ownedPath -Recurse -Force -ErrorAction Stop }
                catch { $Failed = $true; Write-Host 'CONFIG_BACKUP_OUTPUT_CLEANUP_FAILED' }
            }
        }
    }
    if ($OwnTemp) {
        try { Assert-RealPath $TempRoot; Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction Stop }
        catch { $Failed = $true; Write-Host 'CONFIG_BACKUP_TEMP_CLEANUP_FAILED' }
    }
    if ($OwnLock) {
        try {
            Assert-RealPath $LockPath
            if (-not (Test-Path -LiteralPath $LockPath) -or [IO.File]::ReadAllText($LockPath, $Utf8) -cne $LockToken) { throw 'Lock ownership changed' }
            Remove-Item -LiteralPath $LockPath -ErrorAction Stop
        } catch { $Failed = $true; Write-Host 'CONFIG_BACKUP_LOCK_CLEANUP_FAILED' }
    }
}
if ($Failed) { exit 2 }
[pscustomobject]@{ok=$true; first=$First; second=$Second; files=$summary.files; bytes=$summary.bytes} | ConvertTo-Json -Compress
exit 0
