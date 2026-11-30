<#
.SYNOPSIS
    Restore a verified previous application tree.
.DESCRIPTION
    Uses release-lib.ps1 and release_tool.py with the release audit manifest. Drain the sender before swapping directories and preserve current business state and original task settings.
#>
param([Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9-]{3,40}$')][string]$ReleaseId)
. (Join-Path $PSScriptRoot 'release-lib.ps1')
$stamp=(Get-Date).ToString('yyyyMMddTHHmmssfff')+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8)
$resultPath=Join-Path $PSScriptRoot ('rollback-attempt-'+$stamp+'\result.json')
$state='ROLLBACK_FAILED'; $stage='configuration'; $failureStage=$null; $recoveryStage=$null; $recoveryFailureStage=$null; $cleanupFailures=@(); $recovered=$false
$exitCode=3; $snapshot=$null; $tasksTouched=$false; $currentMoved=$false; $previousMoved=$false
try {
    if ($ReleaseId -cmatch '[^a-z0-9-]') { throw 'Invalid release ID' }
    $c=Read-ReleaseConfig
    $stage='lock'
    if (-not (Enter-ReleaseLock ('rollback-'+$ReleaseId))) { $exitCode=4; $state='LOCKED'; throw 'Release lock already exists' }
    $stage='precheck'
    $work=Join-Path $c.releases_root $ReleaseId
    $prev=Join-Path (Split-Path -Parent $c.app_root) ((Split-Path -Leaf $c.app_root)+'.prev-'+$ReleaseId)
    if (Test-Path -LiteralPath $work -PathType Container) { $resultPath=Join-Path $work ('rollback-'+$stamp+'.json') }
    $stage='precheck'
    $manifest=Join-Path $work 'prev-manifest.json'
    if (-not (Test-Path -LiteralPath $prev -PathType Container) -or -not (Test-Path -LiteralPath $manifest -PathType Leaf)) { throw 'Previous release or manifest missing' }
    $moved=Join-Path (Split-Path -Parent $c.app_root) ((Split-Path -Leaf $c.app_root)+'.rolledback-'+$stamp)
    $script:LogPath=Join-Path $work 'release.log'
    Write-Status 'MANUAL_ROLLBACK; checking previous tree and sending'
    Invoke-Tool -Arguments @('verify-tree','--root',$prev,'--manifest',$manifest,'--ignore-pycache') | Out-Null
    $stage='preview'
    Wait-NoSending $c
    $stage='snapshot'
    $snapshot=Get-TaskSnapshot $c
    Write-JsonFile (Join-Path $work ('rollback-tasks-before-'+$stamp+'.json')) $snapshot
    $tasksTouched=$true
    $exitCode=2
    $stage='drain'
    Wait-WorkerStopped $c
    $stage='stop'
    Stop-Managed $c
    $stage='current-manifest'
    $currentManifest=Join-Path $work ('rollback-current-manifest-'+$stamp+'.json')
    Invoke-Tool -Arguments @('manifest','--root',$c.app_root,'--out',$currentManifest) | Out-Null
    $stage='gate'
    Remove-EmptyGate $c
    $stage='swap'; $exitCode=3
    # Preserve the current code tree for compensation before activating the retained previous tree.
    [IO.Directory]::Move($c.app_root,$moved); $currentMoved=$true
    [IO.Directory]::Move($prev,$c.app_root); $previousMoved=$true
    Invoke-Tool -Arguments @('verify-tree','--root',$c.app_root,'--manifest',$manifest,'--ignore-pycache') | Out-Null
    $stage='restore-tasks'
    Restore-Tasks $c $snapshot
    $stage='readiness'
    Wait-Ready $c $snapshot -OriginalHealth
    $stage='postverify'
    Invoke-Tool -Arguments @('postverify','--app',$c.app_root,'--base-url','http://127.0.0.1:8334','--host',$c.web_host,'--out',(Join-Path $work ('rollback-postverify-'+$stamp+'.json'))) | Out-Null
    Write-Status 'ROLLBACK_POSTVERIFIED'
    $stage='result'
    Write-OperationResult $resultPath $c @{state='ROLLED_BACK';id=$ReleaseId;exit_code=0} $prev $null $moved
    $state='ROLLED_BACK'
    Write-Status 'MANUAL_ROLLBACK_READY'; $exitCode=0
} catch {
    $failureStage=$stage
    Write-Status ('MANUAL_ROLLBACK_FAILED: ' + (Get-SafeReason $_)) -Recovery
    try {
        # If rollback itself fails after moving code, restore the pre-rollback tree by whole-directory renames.
        if ($currentMoved) {
            $recoveryStage='drain'
            Wait-WorkerStopped $c
            $recoveryStage='stop'
            Stop-Managed $c
            $recoveryStage='directories'
            if ($previousMoved) { [IO.Directory]::Move($c.app_root,$prev) }
            [IO.Directory]::Move($moved,$c.app_root)
            $recoveryStage='verify-tree'
            Invoke-Tool -Arguments @('verify-tree','--root',$c.app_root,'--manifest',$currentManifest,'--ignore-pycache') | Out-Null
            $recoveryStage='gate'
            Remove-EmptyGate $c
        }
        if ($tasksTouched) {
            $recoveryStage='restore-tasks'
            Restore-Tasks $c $snapshot
            $recoveryStage='readiness'
            Wait-Ready $c $snapshot -OriginalHealth
        }
        $recovered=$true
    } catch {
        $recoveryFailureStage=$recoveryStage
        Write-Status ('ROLLBACK_STEP_FAILED: ' + (Get-SafeReason $_)) -Recovery
        $exitCode=5; $state='RESTORE_FAILED'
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
        if ($state -ne 'WORKER_NOT_DRAINED') { Show-Recovery $c $moved $prev }
    }
} finally {
    try { Remove-OwnedStop } catch { if ('stop-file' -notin $cleanupFailures) { $cleanupFailures += 'stop-file' }; if (-not $failureStage) { $failureStage='cleanup-stop-file' }; $exitCode=5; if ($state -ne 'WORKER_NOT_DRAINED') { $state='CLEANUP_FAILED' }; Write-Host 'Could not remove owned worker stop file.' }
    try { Exit-ReleaseLock } catch { $cleanupFailures += 'lock'; if (-not $failureStage) { $failureStage='cleanup-lock' }; $exitCode=5; if ($state -ne 'WORKER_NOT_DRAINED') { $state='CLEANUP_FAILED' }; Write-Host 'Could not release owned lock.' }
    try {
        Write-OperationResult $resultPath $c @{state=$state;id=$ReleaseId;exit_code=$exitCode;failure_stage=$failureStage;recovery_failure_stage=$recoveryFailureStage;cleanup_failures=$cleanupFailures;stage=$stage;original_restored=$recovered} $prev $null $moved
    } catch { $exitCode=5; Write-Host 'Could not write rollback result; retain console output.' }
}
exit $exitCode
