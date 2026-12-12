$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot 'runtime'
$zip = Join-Path $env:TEMP 'python-3.12.10-embed-amd64.zip'
try {
    $url = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip'
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
    if (Test-Path $runtime) { Remove-Item -LiteralPath $runtime -Recurse -Force }
    New-Item -ItemType Directory -Path $runtime | Out-Null
    Expand-Archive -LiteralPath $zip -DestinationPath $runtime -Force
    $pth = Join-Path $runtime 'python312._pth'
    if (Test-Path $pth) {
        $content = Get-Content -LiteralPath $pth
        $content = $content | ForEach-Object { if ($_ -eq '#import site') { 'import site' } else { $_ } }
        Set-Content -LiteralPath $pth -Value $content -Encoding ASCII
    }
} finally {
    if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }
}
