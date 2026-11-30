<#
.SYNOPSIS
    Provide shared Windows release and rollback operations.
.DESCRIPTION
    Dot-sourced by release.ps1 and rollback.ps1; keep this library outside app_root. Preserve lock ownership, drain the sender before stopping processes and restore original task states.
#>
# Shared by release.ps1 and rollback.ps1. Keep this file outside app_root.
$ErrorActionPreference = 'Stop'
$script:Python = 'C:\A1\web-venv\Scripts\python.exe'
$script:Tool = Join-Path $PSScriptRoot 'release_tool.py'
$script:LockPath = 'C:\A1\deploy\release.lock'
$script:OwnLock = $false
$script:LockToken = $null
$script:OwnStop = $false
$script:StopToken = $null
$script:StopPath = $null
$script:LogPath = $null
$script:Utf8 = New-Object Text.UTF8Encoding($false)
$env:PYTHONUTF8='1'
$env:PYTHONIOENCODING='utf-8'
$env:PYTHONDONTWRITEBYTECODE='1'
$OutputEncoding=$script:Utf8
[Console]::OutputEncoding=$script:Utf8

# Write a timestamped status line; permit recovery to continue if logging fails.
function Write-Status([string]$Message, [switch]$Recovery) {
    $line = (Get-Date).ToString('o') + ' ' + $Message
    Write-Host $line
    if ($script:LogPath) {
        try { [IO.File]::AppendAllText($script:LogPath, $line + "`r`n", $script:Utf8) }
        catch {
            Write-Host 'STATUS_LOG_WRITE_FAILED; retain console output.'
            if (-not $Recovery) { throw 'Status log write failed' }
        }
    }
}
# Return an allowlisted failure reason or only the exception type to avoid leaking private data.
function Get-SafeReason($ErrorRecord) {
    $message = $ErrorRecord.Exception.Message
    $knownReasons = @(
        'Archive extraction failed'
        'Configuration requires absolute local paths without traversal'
        'Copied package hash mismatch'
        'Current app preview failed'
        'Database owner gate is not an empty real directory'
        'Directory renames require the same volume'
        'Health URLs must use local HTTP'
        'Injected after-swap failure'
        'Injected readiness failure'
        'Invalid release ID'
        'Invalid scope hash'
        'Invalid timeout or test setting'
        'Invalid token file'
        'Managed paths must not use reparse points'
        'Managed paths must not be volume roots'
        'Release lock already exists'
        'Worker drain timed out'
        'Worker still running; refusing to force stop'
        'Managed processes did not stop'
        'Managed roots must not overlap'
        'Missing configuration key'
        'One or more task states could not be restored'
        'Package hash mismatch'
        'Preserved directory already exists'
        'Preview sending counts missing or invalid'
        'Previous release or manifest missing'
        'Readiness timed out'
        'Release ID already used; choose a fresh ID'
        'Release tool verification failed'
        'Sending wait timed out'
        'Status log write failed'
        'Task snapshot incomplete'
        'Test faults are not enabled'
        'Unexpected task list'
    )
    if ($knownReasons -ccontains $message -and $message.Length -le 120 -and $message -cmatch '\A[A-Za-z0-9 ;:,._/()-]+\z') { return $message }
    return 'unexpected ' + $ErrorRecord.Exception.GetType().FullName
}
# Serialize operation evidence as UTF-8 JSON.
function Write-JsonFile([string]$Path, $Value) {
    [IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 20), $script:Utf8)
}
# Validate fixed tasks, local health URLs and safe nonoverlapping managed roots.
function Read-ReleaseConfig {
    $c = [IO.File]::ReadAllText('C:\A1\deploy\release.json', $script:Utf8) | ConvertFrom-Json
    foreach ($key in @('app_root','releases_root','state_dir','private_config','organization_id','owner_scope_sha256','backups_root','second_copy_root','tasks','backup_task','web_health_url','web_host','asr_health_url','asr_token_file','ready_timeout_seconds','sending_wait_seconds','allow_test_faults')) {
        if ($null -eq $c.PSObject.Properties[$key]) { throw 'Missing configuration key' }
    }
    if (($c.tasks -join ',') -cne 'A1-Sender,A1-DirRefresh,A1-Web,A1-ASR' -or $c.backup_task -cne 'A1-Backup') { throw 'Unexpected task list' }
    if ([int]$c.ready_timeout_seconds -le 0 -or [int]$c.sending_wait_seconds -lt 0 -or $c.allow_test_faults -isnot [bool]) { throw 'Invalid timeout or test setting' }
    if ($c.owner_scope_sha256 -cnotmatch '^[a-f0-9]{64}$') { throw 'Invalid scope hash' }
    foreach ($key in @('app_root','releases_root','state_dir','private_config','backups_root','second_copy_root','asr_token_file')) {
        if ($c.$key -notmatch '^[A-Za-z]:\\' -or $c.$key -match '(^|[\\/])\.\.([\\/]|$)') { throw 'Configuration requires absolute local paths without traversal' }
        $full=[IO.Path]::GetFullPath($c.$key)
        $normalized=$full.TrimEnd([char[]]'\/')
        if ($normalized -eq [IO.Path]::GetPathRoot($full).TrimEnd([char[]]'\/')) { throw 'Managed paths must not be volume roots' }
        $c.$key=$normalized
        $probe=$normalized
        while ($probe) {
            if ((Test-Path -LiteralPath $probe) -and ((Get-Item -LiteralPath $probe -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Managed paths must not use reparse points' }
            $parent=[IO.Path]::GetDirectoryName($probe)
            if ($parent -eq $probe) { break }; $probe=$parent
        }
    }
    $roots = @($c.app_root,$c.releases_root,$c.state_dir,$c.backups_root,$c.second_copy_root)
    for ($i=0; $i -lt $roots.Count; $i++) {
        for ($j=$i+1; $j -lt $roots.Count; $j++) {
            if ($roots[$i] -eq $roots[$j] -or $roots[$i].StartsWith($roots[$j]+'\',[StringComparison]::OrdinalIgnoreCase) -or $roots[$j].StartsWith($roots[$i]+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Managed roots must not overlap' }
        }
    }
    if ([IO.Path]::GetPathRoot($c.app_root) -ne [IO.Path]::GetPathRoot($c.releases_root)) { throw 'Directory renames require the same volume' }
    foreach ($url in @($c.web_health_url,$c.asr_health_url)) {
        $u = [Uri]$url
        if ($u.Scheme -ne 'http' -or $u.Host -ne '127.0.0.1' -or $u.UserInfo) { throw 'Health URLs must use local HTTP' }
    }
    return $c
}
# Exclusively create the release lock and retain a token proving this invocation owns it.
function Enter-ReleaseLock([string]$Id) {
    try { $stream = [IO.File]::Open($script:LockPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None) }
    catch [IO.IOException] { if (Test-Path -LiteralPath $script:LockPath) { return $false }; throw }
    $script:OwnLock = $true
    try {
        $script:LockToken=[Guid]::NewGuid().ToString('N')
        $bytes = $script:Utf8.GetBytes($script:LockToken)
        $stream.Write($bytes,0,$bytes.Length)
        $stream.Flush()
    } finally { $stream.Dispose() }
    return $true
}
# Remove the release lock only when its token still belongs to this invocation.
function Exit-ReleaseLock {
    if ($script:OwnLock) {
        if ((Test-Path -LiteralPath $script:LockPath) -and [IO.File]::ReadAllText($script:LockPath,$script:Utf8) -ceq $script:LockToken) { Remove-Item -LiteralPath $script:LockPath }
        $script:OwnLock=$false
    }
}
# Run a native command without relaying stderr and return its real exit code and captured output.
function Invoke-NativeQuiet([string]$Executable, [string[]]$Arguments, [string]$InputText=$null, [int]$TimeoutSeconds=0) {
    # Windows PowerShell treats native stderr as ErrorRecord. Use the real exit
    # code rather than ErrorAction Stop; never emit captured stdout/stderr.
    $null=Get-Command -Name $Executable -CommandType Application -ErrorAction Stop
    if ($TimeoutSeconds -gt 0) {
        if ($InputText) { throw 'Timed native input is not supported' }
        $stdout=[IO.Path]::GetTempFileName(); $stderr=[IO.Path]::GetTempFileName()
        try {
            # Start-Process joins ArgumentList: quote each argument using Windows CRT rules.
            $quoted=@($Arguments | ForEach-Object { '"'+[regex]::Replace([regex]::Replace($_,'(\\*)"','$1$1\"'),'(\\+)$','$1$1')+'"' })
            $process=Start-Process -FilePath $Executable -ArgumentList $quoted -NoNewWindow -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
            # Keep the process handle open so Windows PowerShell 5.1 can read ExitCode reliably.
            $null=$process.Handle
            if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
                # venv python.exe has a base-Python child; kill descendants as well.
                $all=@(Get-CimInstance Win32_Process)
                $ids=@([int]$process.Id)
                do {
                    $children=@($all | Where-Object { $_.ParentProcessId -in $ids -and $_.ProcessId -notin $ids } | ForEach-Object { [int]$_.ProcessId })
                    $ids += $children
                } while ($children.Count -gt 0)
                [array]::Reverse($ids)
                foreach ($processId in $ids) { Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue }
                return [pscustomobject]@{Code=1; Output=''}
            }
            $process.WaitForExit()
            return [pscustomobject]@{Code=$(if ($null -eq $process.ExitCode) { 1 } else { $process.ExitCode }); Output=[IO.File]::ReadAllText($stdout,$script:Utf8).TrimEnd()}
        } finally {
            if ($process) {
                if (-not $process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
                $process.Dispose()
            }
            Remove-Item -LiteralPath $stdout,$stderr -ErrorAction SilentlyContinue
        }
    }
    $ErrorActionPreference='Continue'
    $global:LASTEXITCODE=1
    if ($null -ne $InputText -and $InputText.Length -gt 0) { $output=$InputText | & $Executable @Arguments 2>$null }
    else { $output=& $Executable @Arguments 2>$null }
    return [pscustomobject]@{Code=$global:LASTEXITCODE; Output=($output -join "`n")}
}
# Run release_tool.py and decode its JSON only after a successful exit.
function Invoke-Tool([string[]]$Arguments) {
    $r=Invoke-NativeQuiet -Executable $script:Python -Arguments (@($script:Tool)+$Arguments)
    if ($r.Code -ne 0) { throw 'Release tool verification failed' }
    return ($r.Output | ConvertFrom-Json)
}
# Capture Enabled and State for managed resident and one-shot tasks before any changes.
function Get-TaskSnapshot($C) {
    return @(foreach ($name in @($C.tasks) + @($C.backup_task)) {
        $t = Get-ScheduledTask -TaskName $name
        [pscustomobject]@{ Name=$name; Enabled=[bool]$t.Settings.Enabled; State=[string]$t.State }
    })
}
# Find managed command shells, Python launchers and their application processes.
function Get-ManagedProcesses {
    # Match both venv launchers and base Python children, plus looping cmd shells.
    return @(Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -in @('python.exe','pythonw.exe','cmd.exe')) -and
        ($_.CommandLine -match '(?i)(personal_runner\.py|asr_service\.py|owner_push_admin\.py["'']?\s+["'']?run-worker|directory_refresh_runner\.py|daily-backup\.py|run-web\.cmd|run-asr\.cmd|run-sender\.cmd|run-dir-refresh\.cmd)')
    })
}
# Request cooperative sender shutdown with an owned stop file and wait for every worker to exit.
function Wait-WorkerStopped($C) {
    Write-Status 'DRAINING sender' -Recovery
    if (-not $script:OwnStop) {
        $script:StopPath=Join-Path $C.state_dir 'config\owner-push-worker.stop'
        $stream=[IO.File]::Open($script:StopPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::Read)
        $script:OwnStop=$true
        try {
            $script:StopToken=[Guid]::NewGuid().ToString('N')
            $bytes=$script:Utf8.GetBytes($script:StopToken)
            $stream.Write($bytes,0,$bytes.Length)
            $stream.Flush()
        } finally { $stream.Dispose() }
    }
    $until=(Get-Date).AddSeconds([int]$C.sending_wait_seconds)
    do {
        $workers=@(Get-CimInstance Win32_Process | Where-Object {
            $_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -match '(?i)owner_push_admin\.py["'']?\s+["'']?run-worker'
        })
        if ($workers.Count -eq 0) { Write-Status 'SENDER_DRAINED' -Recovery; return }
        if ((Get-Date) -ge $until) { throw 'Worker drain timed out' }
        Start-Sleep -Milliseconds ([int][Math]::Min(2000,[Math]::Max(1,($until-(Get-Date)).TotalMilliseconds)))
    } while ($true)
}
# Remove only the unchanged stop file created by this invocation; report ownership loss.
function Remove-OwnedStop {
    if ($script:OwnStop) {
        if (-not (Test-Path -LiteralPath $script:StopPath) -or [IO.File]::ReadAllText($script:StopPath,$script:Utf8) -cne $script:StopToken) {
            if ('stop-file' -notin $script:cleanupFailures) { $script:cleanupFailures += 'stop-file' }
            throw 'Owned worker stop file missing or replaced'
        }
        Remove-Item -LiteralPath $script:StopPath -ErrorAction Stop
        $script:OwnStop=$false
    }
}
# Refuse a live sender, disable task triggers and stop managed shells and child processes.
function Stop-Managed($C) {
    $workers=@(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -match '(?i)owner_push_admin\.py["'']?\s+["'']?run-worker'
    })
    if ($workers.Count -gt 0) { throw 'Worker still running; refusing to force stop' }
    # Disable every trigger first, then stop shells and repeatedly kill all children.
    foreach ($name in @($C.tasks) + @($C.backup_task)) { Disable-ScheduledTask -TaskName $name | Out-Null }
    foreach ($name in @($C.tasks) + @($C.backup_task)) { Stop-ScheduledTask -TaskName $name }
    $until = (Get-Date).AddSeconds(60)
    do {
        $processes = @(Get-ManagedProcesses)
        if ($processes.Count -eq 0) { return }
        $processes | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $until)
    if (@(Get-ManagedProcesses).Count -gt 0) { throw 'Managed processes did not stop' }
}
# Restore the snapshot while preserving one-shot Enabled flags without starting those tasks.
function Restore-Tasks($C, $Snapshot) {
    Remove-OwnedStop
    $names = @($C.tasks); [array]::Reverse($names)
    $errors = 0
    foreach ($name in $names + @($C.backup_task)) {
        try {
            $before = @($Snapshot | Where-Object { $_.Name -eq $name })[0]
            if ($null -eq $before) { throw 'Task snapshot incomplete' }
            if ($name -in @('A1-DirRefresh','A1-Backup')) {
                if ($before.Enabled) { Enable-ScheduledTask -TaskName $name | Out-Null }
                else { Disable-ScheduledTask -TaskName $name | Out-Null }
                continue
            }
            if ($before.Enabled -or $before.State -eq 'Running') { Enable-ScheduledTask -TaskName $name | Out-Null }
            if ($before.State -eq 'Running' -and (Get-ScheduledTask -TaskName $name).State -ne 'Running') { Start-ScheduledTask -TaskName $name }
            if ($before.State -ne 'Running' -and (Get-ScheduledTask -TaskName $name).State -eq 'Running') { Stop-ScheduledTask -TaskName $name }
            if (-not $before.Enabled) { Disable-ScheduledTask -TaskName $name | Out-Null }
        } catch { $errors++ }
    }
    if ($errors) { throw 'One or more task states could not be restored' }
}
# Remove a stale database-owner gate only when it is an empty real directory.
function Remove-EmptyGate($C) {
    $gate = Join-Path $C.state_dir 'data\database-owner'
    if (Test-Path -LiteralPath $gate) {
        $item=Get-Item -LiteralPath $gate -Force
        if (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or @(Get-ChildItem -LiteralPath $gate -Force).Count -ne 0) { throw 'Database owner gate is not an empty real directory' }
        Remove-Item -LiteralPath $gate
    }
}
# Give SYSTEM and Administrators full control and the service account read/execute access throughout the app tree.
function Set-AppAcl([string]$Root) {
    $paths = @(Get-Item -LiteralPath $Root) + @(Get-ChildItem -LiteralPath $Root -Force -Recurse)
    foreach ($p in $paths) {
        if ($p.PSIsContainer) { $a=New-Object Security.AccessControl.DirectorySecurity; $inherit='ContainerInherit,ObjectInherit' }
        else { $a=New-Object Security.AccessControl.FileSecurity; $inherit='None' }
        $a.SetAccessRuleProtection($true,$false)
        foreach ($sid in @('S-1-5-18','S-1-5-32-544')) { $a.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule((New-Object Security.Principal.SecurityIdentifier($sid)),'FullControl',$inherit,'None','Allow'))) }
        $a.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule("$env:COMPUTERNAME\a1svc",'ReadAndExecute',$inherit,'None','Allow')))
        Set-Acl -LiteralPath $p.FullName -AclObject $a
    }
}
# Require valid zero in-flight counts from both outboxes before progressing, without replaying sends.
function Wait-NoSending($C) {
    $until=(Get-Date).AddSeconds([int]$C.sending_wait_seconds)
    do {
        $r=Invoke-NativeQuiet -TimeoutSeconds 60 -Executable $script:Python -Arguments @((Join-Path $C.app_root 'owner_push_admin.py'),'preview','--state-dir',$C.state_dir,'--private-config',$C.private_config,'--organization-id',$C.organization_id,'--owner-scope-sha256',$C.owner_scope_sha256)
        if ($r.Code -ne 0) { throw 'Current app preview failed' }
        $status = $r.Output | ConvertFrom-Json
        $a=$status.status.counts.sending; $b=$status.employee_status.counts.sending
        if ($null -eq $a -or $null -eq $b -or "$a" -notmatch '^\d+$' -or "$b" -notmatch '^\d+$') { throw 'Preview sending counts missing or invalid' }
        if ([long]$a -eq 0 -and [long]$b -eq 0) { return }
        if ((Get-Date) -ge $until) { throw 'Sending wait timed out' }
        Start-Sleep -Seconds ([Math]::Min(10,[Math]::Max(1,($until-(Get-Date)).TotalSeconds)))
    } while ($true)
}
# Check local Web/ASR health and original task settings within the readiness deadline.
function Wait-Ready($C, $Snapshot, [switch]$OriginalHealth) {
    $checkWeb=(-not $OriginalHealth) -or @($Snapshot | Where-Object { $_.Name -eq 'A1-Web' -and $_.State -eq 'Running' }).Count -gt 0
    $checkAsr=(-not $OriginalHealth) -or @($Snapshot | Where-Object { $_.Name -eq 'A1-ASR' -and $_.State -eq 'Running' }).Count -gt 0
    if (-not $checkWeb -and -not $checkAsr) { Write-Status 'READY_SKIPPED: web/asr were not running before' }
    $until=(Get-Date).AddSeconds([int]$C.ready_timeout_seconds)
    do {
        $ok=$false
        try {
            $remaining=[Math]::Max(1,[Math]::Min(20,[int]($until-(Get-Date)).TotalSeconds))
            $webOk=$true; $asrOk=$true
            if ($checkWeb) {
                $web=Invoke-NativeQuiet -Executable 'curl.exe' -Arguments @('-sS','--max-time',"$remaining",'-o','NUL','-w','%{http_code}','-H',('Host: '+$C.web_host),'-H','X-Forwarded-Proto: https',$C.web_health_url)
                $webOk=($web.Code -eq 0 -and $web.Output -eq '200')
            }
            if ($checkAsr) {
                $token=[IO.File]::ReadAllText($C.asr_token_file,$script:Utf8).Trim()
                if (-not $token -or $token -match '[\r\n]') { throw 'Invalid token file' }
                $escaped=$token.Replace('\','\\').Replace('"','\"')
                # Pass the ASR token through stdin configuration rather than exposing it in process arguments.
                $curlConfig='header = "X-A1-ASR-Token: '+$escaped+'"'
                $remaining=[Math]::Max(1,[Math]::Min(20,[int]($until-(Get-Date)).TotalSeconds))
                $asr=Invoke-NativeQuiet -Executable 'curl.exe' -Arguments @('--config','-','-sS','--fail','--max-time',"$remaining",$C.asr_health_url) -InputText $curlConfig
                $asrOk=($asr.Code -eq 0 -and ($asr.Output | ConvertFrom-Json).status -eq 'ready')
            }
            $tasksOk=$true
            foreach ($before in $Snapshot) {
                $now=Get-ScheduledTask -TaskName $before.Name
                if ([bool]$now.Settings.Enabled -ne [bool]$before.Enabled -or ($before.Name -in @('A1-ASR','A1-Web','A1-Sender') -and $before.State -eq 'Running' -and $now.State -ne 'Running')) { $tasksOk=$false }
            }
            $ok=$webOk -and $asrOk -and $tasksOk
        } catch { $ok=$false }
        finally { $token=$null; $escaped=$null; $curlConfig=$null; $asr=$null }
        if ($ok -and (Get-Date) -le $until) { return }
        if ((Get-Date) -ge $until) { throw 'Readiness timed out' }
        Start-Sleep -Seconds 2
    } while ($true)
}
# Record actual directory, task, stop-file and lock state in operation evidence.
function Write-OperationResult([string]$Path, $C, $Value, [string]$Prev, [string]$Failed, [string]$Rolledback) {
    $directories=@{}
    foreach ($entry in @(@('app',$C.app_root),@('prev',$Prev),@('failed',$Failed),@('rolledback',$Rolledback))) {
        $exists=$false
        if ($entry[1]) { $exists=Test-Path -LiteralPath $entry[1] -PathType Container }
        $directories[$entry[0]]=@{path=$entry[1];exists=[bool]$exists}
    }
    $Value.directories=$directories
    $Value.tasks=@(foreach ($name in @('A1-ASR','A1-Web','A1-Sender','A1-DirRefresh','A1-Backup')) {
        try { $task=Get-ScheduledTask -TaskName $name; @{name=$name;enabled=[bool]$task.Settings.Enabled;state=[string]$task.State} }
        catch { @{name=$name;state='UNAVAILABLE'} }
    })
    $Value.stop_file_exists=($script:StopPath -and (Test-Path -LiteralPath $script:StopPath))
    $Value.lock_exists=[bool](Test-Path -LiteralPath $script:LockPath)
    $Value.time=(Get-Date).ToString('o')
    $parent=Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent | Out-Null }
    Write-JsonFile $Path $Value
}
# Print conservative manual recovery steps based on retained directories without changing state.
function Show-Recovery($C, [string]$Old, [string]$Moved) {
    Write-Host 'MANUAL RECOVERY REQUIRED: verify actual task states in the result; leave A1-Caddy running.'
    foreach ($path in @($C.app_root,$Old,$Moved) | Select-Object -Unique) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Container)) { Write-Host "EXISTING directory: $path" }
    }
    if ($Old -and $Old -ne $C.app_root -and (Test-Path -LiteralPath $Old -PathType Container)) {
        Write-Host 'After stopping managed tasks/processes, verify the retained old tree against its manifest. Move any current app aside under a NEW name, then move the verified old tree to app_root.'
    } elseif (Test-Path -LiteralPath $C.app_root -PathType Container) {
        Write-Host 'app_root exists; verify its matching manifest before moving anything. The old tree may already be restored.'
    } else { Write-Host 'app_root is absent; identify and verify an existing retained tree before moving it to app_root.' }
    Write-Host 'Never merge directories. Remove only an EMPTY database-owner; remove only this invocation stop file before restoring tasks. Restore resident task states and one-shot Enabled only; check original Web/ASR readiness. Do not restore state or replay sends.'
}
