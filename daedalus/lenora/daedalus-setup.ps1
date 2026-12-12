# daedalus's first-logon setup - homelab/daedalus.
#
# autounattend.xml runs this once, elevated, as the account it creates, from
# daedalus-install.iso. Each step logs and carries on if it fails. The full log
# goes to C:\daedalus-setup.log and a one-line result to C:\daedalus-setup.status
# ("ok", or "failed: <steps>"). Every step is safe to repeat, so after a failure
# run it again from the CD drive. It restarts Windows when it is done.
#
# Versions are pinned here. Bump one by a pull request, then reinstall.

$WixVersion = '6.0.2'
$WixExtensions = @('WixToolset.UI.wixext', 'WixToolset.Util.wixext')
$Packages = [ordered]@{
    'Git.Git'                                = @()
    'Microsoft.VisualStudioCode'             = @('--scope', 'machine')
    'Microsoft.DotNet.SDK.10'                = @()
    # The MSVC linker and Windows SDK, which Rust's msvc toolchain needs.
    'Microsoft.VisualStudio.2022.BuildTools' = @('--override', '--wait --quiet --norestart --nocache --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended')
    'Rustlang.Rustup'                        = @()
}
# winget results that are not failures: success, already installed, no newer
# version, and the two "needs a restart" codes (the restart comes at the end).
$WingetOk = @(0, -1978335135, -1978335189, -1978334967, -1978334966)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$here = $PSScriptRoot
$failed = New-Object System.Collections.Generic.List[string]
Start-Transcript -Path C:\daedalus-setup.log -Append | Out-Null

function Step([string]$Name, [scriptblock]$Body) {
    Write-Host "== $Name"
    try { & $Body } catch { Write-Host "!! $Name failed: $_"; $failed.Add($Name) }
}

function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Assert-Exit([string]$What) {
    if ($LASTEXITCODE -ne 0) { throw "$What exited $LASTEXITCODE" }
}

Step 'VirtIO guest tools and agent' {
    # Trust the drivers' publisher first, or the installer stops to ask.
    $cat = Get-ChildItem -LiteralPath (Join-Path $here '$WinPEDriver$') -Recurse -Filter *.cat |
        Select-Object -First 1
    $store = New-Object System.Security.Cryptography.X509Certificates.X509Store('TrustedPublisher', 'LocalMachine')
    $store.Open('ReadWrite')
    $store.Add((Get-AuthenticodeSignature -LiteralPath $cat.FullName).SignerCertificate)
    $store.Close()
    $p = Start-Process -FilePath (Join-Path $here 'virtio-win-guest-tools.exe') `
        -ArgumentList '/install', '/quiet', '/norestart' -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { throw "installer exited $($p.ExitCode)" }
}

# SLAAC from the MAC, like every other guest, so the ULA in DNS stays true
# across reinstalls. Windows otherwise picks a random interface identifier.
# netsh's "set global randomizeidentifiers=disabled" reported success here
# and changed nothing (build 26300), so this asks the cmdlet and checks.
Step 'IPv6 address from the MAC' {
    Set-NetIPv6Protocol -RandomizeIdentifiers Disabled -UseTemporaryAddresses Disabled
    if ((Get-NetIPv6Protocol).RandomizeIdentifiers -ne 'Disabled') { throw 'still randomised' }
}

Step 'Private network profile' {
    Get-NetConnectionProfile | Set-NetConnectionProfile -NetworkCategory Private
}

Step 'OpenSSH server' {
    Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0 | Out-Null
    $keys = 'C:\ProgramData\ssh\administrators_authorized_keys'
    New-Item -ItemType Directory -Force -Path C:\ProgramData\ssh | Out-Null
    Copy-Item -LiteralPath (Join-Path $here 'administrators_authorized_keys') -Destination $keys -Force
    # sshd ignores the file unless only Administrators and SYSTEM can write it.
    icacls.exe $keys /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
    Assert-Exit 'icacls'
    New-Item -Path HKLM:\SOFTWARE\OpenSSH -Force | Out-Null
    New-ItemProperty -Path HKLM:\SOFTWARE\OpenSSH -Name DefaultShell -PropertyType String -Force `
        -Value "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" | Out-Null
    if (-not (Get-NetFirewallRule -Name OpenSSH-Server-In-TCP -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name OpenSSH-Server-In-TCP -DisplayName 'OpenSSH Server (sshd)' `
            -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow | Out-Null
    }
    Set-Service -Name sshd -StartupType Automatic
    Start-Service -Name sshd
}

# On a fresh install winget is registered a little after the first logon.
Step 'winget' {
    for ($i = 0; -not (Get-Command winget.exe -ErrorAction SilentlyContinue); $i++) {
        if ($i -ge 60) { throw 'winget did not appear within 10 minutes' }
        Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe `
            -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 10
    }
    winget source update --disable-interactivity | Out-Null
}

foreach ($id in $Packages.Keys) {
    Step $id {
        winget install --exact --id $id --source winget --silent --disable-interactivity `
            --accept-package-agreements --accept-source-agreements @($Packages[$id])
        if ($LASTEXITCODE -notin $WingetOk) { throw "winget exited $LASTEXITCODE" }
    }
}

Step "WiX $WixVersion" {
    Update-Path
    $wix = Join-Path $env:USERPROFILE '.dotnet\tools\wix.exe'
    $verb = if (Test-Path -LiteralPath $wix) { 'update' } else { 'install' }
    dotnet tool $verb --global wix --version $WixVersion
    Assert-Exit "dotnet tool $verb wix"
    foreach ($ext in $WixExtensions) {
        & $wix extension add --global "$ext/$WixVersion"
        Assert-Exit "wix extension add $ext"
    }
}

Step 'Rust, msvc toolchain' {
    Update-Path
    $rustup = Join-Path $env:USERPROFILE '.cargo\bin\rustup.exe'
    & $rustup default stable-x86_64-pc-windows-msvc
    Assert-Exit 'rustup default'
    & $rustup component add clippy rustfmt
    Assert-Exit 'rustup component add'
}

# Windows keeps the one-time logon's password in the registry; take it out.
Step 'Clear the automatic logon' {
    $winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Set-ItemProperty -Path $winlogon -Name AutoAdminLogon -Value '0'
    Remove-ItemProperty -Path $winlogon -Name DefaultPassword -ErrorAction SilentlyContinue
}

$status = if ($failed.Count) { "failed: $($failed -join ', ')" } else { 'ok' }
Set-Content -Path C:\daedalus-setup.status -Value "$status $(Get-Date -Format s)"
Write-Host "== $status"
Stop-Transcript | Out-Null
Restart-Computer -Force
