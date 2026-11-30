param(
    [Parameter(Mandatory, Position=0)]
    [ValidateSet('recon', 'policy', 'parcel')]
    [string] $Project,
    [ValidateRange(1,65535)]
    [int] $Port
)

$ErrorActionPreference = 'Stop'
if ($Project -in @('policy', 'parcel')) {
    $service = if ($Project -eq 'policy') { 'policy-atlas' } else { 'parcel-warehouse' }
    Push-Location (Join-Path $PSScriptRoot $service)
    try {
        $python = if (Test-Path '.venv/Scripts/python.exe') { '.venv/Scripts/python.exe' } else { 'python' }
        if (-not $Port) { $Port = if ($Project -eq 'policy') { 8762 } else { 8764 } }
        Write-Host "$service http://127.0.0.1:$Port"
        & $python app.py --port $Port
        exit $LASTEXITCODE
    } finally { Pop-Location }
}

Push-Location (Join-Path $PSScriptRoot 'recon-desk')
try {
    $jdk = $env:JAVA_HOME
    $java = if ($jdk) { Join-Path $jdk 'bin/java.exe' } else { 'java' }
    $jar = 'target/recon-desk-1.0.0.jar'
    if (-not (Test-Path $jar)) {
        $maven = Get-Command mvn.cmd -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
        if (-not $maven) { throw '请安装 Maven 3.9 或先用 mvn package 构建项目。' }
        $previousJdk = $env:JAVA_HOME
        try {
            if ($jdk) { $env:JAVA_HOME = $jdk }
            & $maven package
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        } finally { $env:JAVA_HOME = $previousJdk }
    }
    if (-not $Port) { $Port = 8311 }
    Write-Host "Recon Desk http://127.0.0.1:$Port"
    & $java -jar $jar "--server.port=$Port"
    exit $LASTEXITCODE
} finally { Pop-Location }
