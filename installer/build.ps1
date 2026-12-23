param(
    [string]$Version = '3.0.0',
    [string]$Wix = 'build\wix',
    [switch]$ReuseBundle
)
$ErrorActionPreference = 'Stop'
function Invoke-BuildTool {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program falló ($LASTEXITCODE)" }
}

Push-Location "$PSScriptRoot\.."
try {
    $python = '.venv\Scripts\python.exe'
    if (!$ReuseBundle) {
        Invoke-BuildTool $python @('-m', 'PyInstaller', '--noconfirm', 'WaveLoad.spec')
    }
    if (!(Test-Path dist\WaveLoad\WaveLoad.exe)) { throw 'Falta el ejecutable' }
    Invoke-BuildTool $python @('installer\notices.py')
    Invoke-BuildTool "$Wix\heat.exe" @('dir', 'dist\WaveLoad', '-nologo', '-ag',
        '-srd', '-scom', '-sreg', '-sfrag', '-cg', 'Payload', '-dr', 'INSTALLDIR',
        '-var', 'var.Bundle', '-t', 'installer\exclude-cache.xsl', '-out', 'build\Payload.wxs')
    Invoke-BuildTool "$Wix\candle.exe" @('-nologo', '-arch', 'x64', "-dVersion=$Version",
        '-dBundle=dist\WaveLoad', '-out', 'build\', 'installer\WaveLoad.wxs', 'build\Payload.wxs')
    $msi = 'dist\WaveLoad-Setup-x64.msi'
    Invoke-BuildTool "$Wix\light.exe" @('-nologo', '-ext', 'WixUIExtension',
        '-cultures:es-es', '-sval', '-spdb', '-out', $msi,
        'build\WaveLoad.wixobj', 'build\Payload.wixobj')
    $hash = (Get-FileHash -Algorithm SHA256 $msi).Hash.ToLowerInvariant()
    "$hash  $(Split-Path $msi -Leaf)" | Set-Content "$msi.sha256" -Encoding Ascii
} finally {
    Pop-Location
}
