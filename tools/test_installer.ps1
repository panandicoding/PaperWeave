# Run only in a disposable GitHub-hosted Windows VM. Never use an existing profile.
param([Parameter(Mandatory)][string]$Package)
$ErrorActionPreference = 'Stop'
$packagePath = (Get-Item -LiteralPath $Package).FullName
$program = Join-Path $env:LOCALAPPDATA 'Programs\PaperWeave'
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'PaperWeave.lnk'
$profilePath = Join-Path $env:LOCALAPPDATA 'PaperWeave'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:RUNNER_OS -ne 'Windows' -or
    (Test-Path -LiteralPath $program) -or (Test-Path -LiteralPath $shortcut) -or
    (Test-Path -LiteralPath $profilePath)) {
    throw 'Installer verification needs a clean, disposable Windows runner.'
}

function Invoke-PaperWeaveInstaller([string]$Operation) {
    $log = Join-Path $env:RUNNER_TEMP "paperweave-$Operation.log"
    $argsList = @("/$Operation", ('"{0}"' -f $packagePath), '/qn', '/norestart', '/L*v', ('"{0}"' -f $log))
    $process = Start-Process -FilePath 'msiexec.exe' -ArgumentList $argsList -WindowStyle Hidden -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        Select-String -LiteralPath $log -Pattern 'Error [0-9]{4}|Return value 3' | Select-Object -First 10
        throw "Windows Installer /$Operation returned $($process.ExitCode)"
    }
}

$exe = Join-Path $program 'PaperWeave.exe'
$data = Join-Path $profilePath 'data'
$marker = Join-Path $data 'test-document.txt'
Invoke-PaperWeaveInstaller 'i'
try {
    if (!(Test-Path -LiteralPath $exe) -or !(Test-Path -LiteralPath $shortcut)) {
        throw 'Missing per-user executable or Start menu shortcut.'
    }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
    if ($link.TargetPath -ne $exe) { throw 'Unexpected shortcut target.' }
    Write-Host 'Per-user installation and Start menu shortcut verified.'
    $process = Start-Process -FilePath $exe -ArgumentList '--smoke-test' -WindowStyle Hidden -PassThru
    if (!$process.WaitForExit(90000) -or $process.ExitCode -ne 0) { throw 'Installed application smoke test failed.' }
    Write-Host 'Installed executable verified static assets, sample data, tracked DOCX and PDF.'
    New-Item -ItemType Directory -Path $data -Force | Out-Null
    Set-Content -LiteralPath $marker -Value 'retain'
} finally {
    Invoke-PaperWeaveInstaller 'x'
}
if ((Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath $shortcut) -or
    (Get-Content -LiteralPath $marker -Raw).Trim() -ne 'retain') {
    throw 'Uninstall must remove the application and shortcut and retain user data.'
}
Write-Host 'Uninstall and retention of the sample user file verified.'
