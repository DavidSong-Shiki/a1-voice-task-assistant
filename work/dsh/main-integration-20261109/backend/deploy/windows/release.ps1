<#
.SYNOPSIS
    Install a verified application package by whole-directory replacement.
.DESCRIPTION
    Uses release-lib.ps1 and release_tool.py to drain services, create two server-side state backups and verify the switch. Recover the prior code tree on failure without restoring business state or replaying sends.
#>
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$PackageSha256,
    [Parameter(Mandatory=$true)][string]$Manifest,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9-]{3,40}$')][string]$ReleaseId,
    [ValidateSet('none','after-swap','ready')][string]$TestFault='none'
)
. (Join-Path $PSScriptRoot 'release-lib.ps1')
$stamp=(Get-Date).ToString('yyyyMMddTHHmmssfff')+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8)
$resultPath=Join-Path $PSScriptRoot ('attempt-'+$stamp+'\result.json')
$state='REJECTED'; $stage='configuration'; $failureStage=$null; $recoveryStage=$null; $recoveryFailureStage=$null; $cleanupFailures=@()
$exitCode=2; $snapshot=$null; $tasksTouched=$false; $swapPhase=$false; $oldMoved=$false; $newMoved=$false
try {
    if ($ReleaseId -cmatch '[^a-z0-9-]') { throw 'Invalid release ID' }
    $c=Read-ReleaseConfig
    if ($TestFault -ne 'none' -and -not $c.allow_test_faults) { throw 'Test faults are not enabled' }
    $stage='lock'
    if (-not (Enter-ReleaseLock $ReleaseId)) { $exitCode=4; $state='LOCKED'; throw 'Release lock already exists' }
    $stage='precheck'
    $work=Join-Path $c.releases_root $ReleaseId
    $prev=Join-Path (Split-Path -Parent $c.app_root) ((Split-Path -Leaf $c.app_root)+'.prev-'+$ReleaseId)
    $failed=Join-Path (Split-Path -Parent $c.app_root) ((Split-Path -Leaf $c.app_root)+'.failed-'+$ReleaseId)
    if (Test-Path -LiteralPath $work) { throw 'Release ID already used; choose a fresh ID' }
    foreach ($path in @($prev,$failed)) { if (Test-Path -LiteralPath $path) { throw 'Preserved directory already exists' } }
    New-Item -ItemType Directory -Path $work | Out-Null
    $resultPath=Join-Path $work 'result.json'
    $stage='candidate'
    $script:LogPath=Join-Path $work 'release.log'
    Write-Status 'LOCKED; checking package'
    if ((Get-FileHash -LiteralPath $Package -Algorithm SHA256).Hash -ine $PackageSha256) { throw 'Package hash mismatch' }
    # Freeze both inputs inside this release's audit directory before using them.
    $archive=Join-Path $work 'package.tar.gz'
    Copy-Item -LiteralPath $Package -Destination $archive
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ine $PackageSha256) { throw 'Copied package hash mismatch' }
    $manifestCopy=Join-Path $work 'package-manifest.json'
    Copy-Item -LiteralPath $Manifest -Destination $manifestCopy
    $candidate=Join-Path $work 'candidate'
    # Validate the entire archive before any extraction: no links, devices, traversal,
    # duplicate/case-colliding paths, drive names or Windows alternate data streams.
    $extract=@'
import pathlib, sys, tarfile
archive, destination = sys.argv[1:]
root = pathlib.Path(destination)
if root.exists(): raise ValueError('candidate exists')
with tarfile.open(archive, 'r:gz') as tar:
    members=tar.getmembers(); seen=set()
    for m in members:
        p=pathlib.PurePosixPath(m.name)
        if not m.name or p.is_absolute() or '..' in p.parts or '\\' in m.name or ':' in m.name or not (m.isfile() or m.isdir()): raise ValueError('unsafe archive')
        if any(part.rstrip(' .') != part or part.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))} for part in p.parts): raise ValueError('unsafe Windows path')
        key=p.as_posix().casefold()
        if key in seen: raise ValueError('duplicate archive member')
        seen.add(key)
    root.mkdir()
    for m in members:
        target=root.joinpath(*pathlib.PurePosixPath(m.name).parts)
        if m.isdir(): target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, target.open('xb') as dst:
                import shutil
                shutil.copyfileobj(src,dst)
'@
    $extracted=Invoke-NativeQuiet -Executable $script:Python -Arguments @('-c',$extract,$archive,$candidate)
    if ($extracted.Code -ne 0) { throw 'Archive extraction failed' }
    Invoke-Tool -Arguments @('verify-tree','--root',$candidate,'--manifest',$manifestCopy) | Out-Null
    Invoke-Tool -Arguments @('syntax','--root',$candidate) | Out-Null
    $stage='retain-assets'
    $retained=Join-Path $work 'retained.json'
    Invoke-Tool -Arguments @('retain-assets','--prev',$c.app_root,'--candidate',$candidate,'--out',$retained) | Out-Null
    Invoke-Tool -Arguments @('verify-tree','--root',$candidate,'--manifest',$manifestCopy,'--extra-manifest',$retained) | Out-Null
    Write-Status 'ASSETS_RETAINED; candidate verified'
    Write-Status 'CANDIDATE_VERIFIED; waiting for zero sending'
    $stage='preview'
    Wait-NoSending $c
    $stage='snapshot'
    $snapshot=Get-TaskSnapshot $c
    Write-JsonFile (Join-Path $work 'tasks-before.json') $snapshot
    $tasksTouched=$true
    $stage='drain'
    Wait-WorkerStopped $c
    $stage='stop'
    Write-Status 'STOPPING tasks and processes'
    Stop-Managed $c
    $stage='backup'
    Write-Status 'STOPPED; creating verified backups'
    $prevManifest=Join-Path $work 'prev-manifest.json'
    Invoke-Tool -Arguments @('manifest','--root',$c.app_root,'--out',$prevManifest) | Out-Null
    foreach ($root in @($c.backups_root,$c.second_copy_root)) { New-Item -ItemType Directory -Force -Path $root | Out-Null }
    $backup=Join-Path $c.backups_root ($ReleaseId+'-prerelease')
    Invoke-Tool -Arguments @('backup-state','--state-dir',$c.state_dir,'--out',$backup) | Out-Null
    Invoke-Tool -Arguments @('copy-verify','--src',$backup,'--dst',(Join-Path $c.second_copy_root $ReleaseId)) | Out-Null
    $stage='gate'
    Remove-EmptyGate $c
    Write-Status 'BACKUPS_VERIFIED; swapping whole directories'
    $stage='swap'
    # Mark entry into the rename phase before either move so partial swaps take the recovery path.
    $swapPhase=$true
    [IO.Directory]::Move($c.app_root,$prev); $oldMoved=$true
    [IO.Directory]::Move($candidate,$c.app_root); $newMoved=$true
    if ($TestFault -eq 'after-swap') { throw 'Injected after-swap failure' }
    $stage='acl-and-verify'
    Set-AppAcl $c.app_root
    Invoke-Tool -Arguments @('verify-tree','--root',$c.app_root,'--manifest',$manifestCopy,'--extra-manifest',$retained,'--ignore-pycache') | Out-Null
    Write-Status 'STARTING original task states'
    $stage='restore-tasks'
    Restore-Tasks $c $snapshot
    $stage='readiness'
    if ($TestFault -eq 'ready') { throw 'Injected readiness failure' }
    Wait-Ready $c $snapshot -OriginalHealth
    $stage='postverify'
    Invoke-Tool -Arguments @('postverify','--app',$c.app_root,'--base-url','http://127.0.0.1:8334','--host',$c.web_host,'--retained',$retained,'--out',(Join-Path $work 'postverify.json')) | Out-Null
    Write-Status 'POSTVERIFIED'
    $stage='result'
    Write-OperationResult $resultPath $c @{state='RELEASED';id=$ReleaseId;exit_code=0;package_sha256=$PackageSha256.ToLowerInvariant()} $prev $failed $null
    $state='RELEASED'
    Write-Status 'RELEASED'; $exitCode=0
} catch {
    $failureStage=$stage
    Write-Status ('RELEASE_FAILED: ' + (Get-SafeReason $_)) -Recovery
    # Recover code directories only; state remains current and sends must never be replayed.
    if ($swapPhase) {
        try {
            Write-Status 'ROLLING_BACK' -Recovery
            $recoveryStage='drain'
            Wait-WorkerStopped $c
            $recoveryStage='stop'
            Stop-Managed $c
            $recoveryStage='directories'
            if ($oldMoved) {
                if ($newMoved) { [IO.Directory]::Move($c.app_root,$failed) }
                [IO.Directory]::Move($prev,$c.app_root)
            }
            $recoveryStage='verify-tree'
            Invoke-Tool -Arguments @('verify-tree','--root',$c.app_root,'--manifest',$prevManifest,'--ignore-pycache') | Out-Null
            $recoveryStage='gate'
            Remove-EmptyGate $c
            $recoveryStage='restore-tasks'
            Restore-Tasks $c $snapshot
            $recoveryStage='readiness'
            Wait-Ready $c $snapshot -OriginalHealth
            $state='ROLLED_BACK'
            Write-Status 'ROLLED_BACK' -Recovery; $exitCode=3
        } catch {
            $recoveryFailureStage=$recoveryStage
            Write-Status ('ROLLBACK_STEP_FAILED: ' + (Get-SafeReason $_)) -Recovery
            $state='ROLLBACK_FAILED'; $exitCode=5
            $drained=$false
            if ($recoveryStage -ne 'drain') {
                try {
                    $recoveryStage='failure-drain'
                    Wait-WorkerStopped $c
                    $drained=$true
                    $recoveryStage='failure-stop'
                    Stop-Managed $c
                } catch {
                    $drained=$false
                    Write-Status ('FAILURE_STOP_REFUSED: ' + (Get-SafeReason $_)) -Recovery
                }
            }
            if (-not $drained) {
                $state='WORKER_NOT_DRAINED'; $exitCode=5
                $failureStage=$recoveryStage; $recoveryFailureStage=$recoveryStage
                foreach ($name in @($c.tasks) + @($c.backup_task)) {
                    try { Disable-ScheduledTask -TaskName $name | Out-Null }
                    catch { Write-Host 'Could not disable a managed task; verify actual task states.' }
                }
                Write-Host 'WORKER_NOT_DRAINED: wait for sender to exit on its own, then follow README manual recovery. Do not stop processes or move directories before sender exits.'
            }
            if ($state -ne 'WORKER_NOT_DRAINED') { Show-Recovery $c $prev $failed }
        }
    } elseif ($tasksTouched) {
        try {
            $recoveryStage='restore-tasks'
            Restore-Tasks $c $snapshot
            $recoveryStage='readiness'
            Wait-Ready $c $snapshot -OriginalHealth
            $state='REJECTED_RESTORED'
            Write-Status 'ORIGINAL_TASK_STATES_RESTORED' -Recovery
        } catch {
            $recoveryFailureStage=$recoveryStage
            Write-Status ('ROLLBACK_STEP_FAILED: ' + (Get-SafeReason $_)) -Recovery
            $state='RESTORE_FAILED'; $exitCode=5
            $drained=$false
            if ($recoveryStage -ne 'drain') {
                try {
                    $recoveryStage='failure-drain'
                    Wait-WorkerStopped $c
                    $drained=$true
                    $recoveryStage='failure-stop'
                    Stop-Managed $c
                } catch {
                    $drained=$false
                    Write-Status ('FAILURE_STOP_REFUSED: ' + (Get-SafeReason $_)) -Recovery
                }
            }
            if (-not $drained) {
                $state='WORKER_NOT_DRAINED'; $exitCode=5
                $failureStage=$recoveryStage; $recoveryFailureStage=$recoveryStage
                foreach ($name in @($c.tasks) + @($c.backup_task)) {
                    try { Disable-ScheduledTask -TaskName $name | Out-Null }
                    catch { Write-Host 'Could not disable a managed task; verify actual task states.' }
                }
                Write-Host 'WORKER_NOT_DRAINED: wait for sender to exit on its own, then follow README manual recovery. Do not stop processes or move directories before sender exits.'
            }
            if ($state -ne 'WORKER_NOT_DRAINED') { Show-Recovery $c $c.app_root $null }
        }
    }
} finally {
    try { Remove-OwnedStop } catch { if ('stop-file' -notin $cleanupFailures) { $cleanupFailures += 'stop-file' }; if (-not $failureStage) { $failureStage='cleanup-stop-file' }; $exitCode=5; if ($state -ne 'WORKER_NOT_DRAINED') { $state='CLEANUP_FAILED' }; Write-Host 'Could not remove owned worker stop file.' }
    try { Exit-ReleaseLock } catch { $cleanupFailures += 'lock'; if (-not $failureStage) { $failureStage='cleanup-lock' }; $exitCode=5; if ($state -ne 'WORKER_NOT_DRAINED') { $state='CLEANUP_FAILED' }; Write-Host 'Could not release owned lock.' }
    try {
        Write-OperationResult $resultPath $c @{state=$state;id=$ReleaseId;exit_code=$exitCode;failure_stage=$failureStage;recovery_failure_stage=$recoveryFailureStage;cleanup_failures=$cleanupFailures;stage=$stage;package_sha256=$PackageSha256.ToLowerInvariant()} $prev $failed $null
    } catch { $exitCode=5; Write-Host 'Could not write result.json; retain console output.' }
}
exit $exitCode
