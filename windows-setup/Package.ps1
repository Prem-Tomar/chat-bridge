# Build privately from the owner workspace. Only the public CA fingerprint is packaged.
param([Parameter(Mandatory)][string]$PublicCA)
$ErrorActionPreference = 'Stop'
$public = [System.Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem([System.IO.File]::ReadAllText((Resolve-Path -LiteralPath $PublicCA).Path))
$hash = $public.GetCertHashString([System.Security.Cryptography.HashAlgorithmName]::SHA256).ToLowerInvariant()
$dest = Join-Path $PSScriptRoot 'Chat-Bridge-Windows-Setup.zip'
if (Test-Path -LiteralPath $dest) {throw 'Archive already exists. Preserve or rename the earlier package first.'}
$stage = Join-Path $PSScriptRoot 'package'
if (Test-Path -LiteralPath $stage) {throw 'Staging folder exists. Use a clean staging folder.'}
New-Item -ItemType Directory -Path $stage | Out-Null
$files = @('START HERE.txt','COORDINATION.md','RULES.md','Set up Chat Bridge.cmd','bridge-setup.exe','trusted-ca.sha256')
$hash | Set-Content -LiteralPath (Join-Path $stage 'trusted-ca.sha256') -Encoding ascii
foreach ($name in $files[0..3]){
    $content = [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot $name)) -replace "\r?\n","`r`n"
    [System.IO.File]::WriteAllText((Join-Path $stage $name),$content)
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'target/release/bridge-setup.exe') -Destination $stage
$paths = foreach ($name in $files) {Join-Path $stage $name}
Compress-Archive -LiteralPath $paths -DestinationPath $dest -CompressionLevel Optimal
$archive = [System.IO.Compression.ZipFile]::OpenRead($dest)
try {
    if ($archive.Entries.Count -ne $files.Count) {throw 'Unexpected archive length'}
    foreach ($name in $files){
        $entry = $archive.GetEntry($name)
        if ($null -eq $entry) {throw "Missing $name"}
        $stream = $entry.Open()
        try {
            $expected = (Get-FileHash -LiteralPath (Join-Path $stage $name)).Hash
            if ((Get-FileHash -InputStream $stream).Hash -ne $expected){throw "Archive mismatch for $name"}
        } finally {$stream.Dispose()}
    }
} finally {$archive.Dispose()}
Get-FileHash -LiteralPath $dest
