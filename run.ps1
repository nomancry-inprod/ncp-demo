param(
    [switch]$Keep,
    [switch]$NoBrowser,
    [switch]$NoPolicy
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

# Build the pinned NC compiler locally if not already on PATH.
$nc = Get-Command nc -ErrorAction SilentlyContinue
if (-not $nc) {
    $localNc = Join-Path (Split-Path -Parent $here) 'nomancry\target\release\nc.exe'
    if (Test-Path $localNc) {
        $env:PATH = (Split-Path -Parent $localNc) + ';' + $env:PATH
    } else {
        Write-Host 'Building NC compiler from ../nomancry ...' -ForegroundColor Cyan
        cargo build --release --manifest-path (Join-Path (Split-Path -Parent $here) 'nomancry\Cargo.toml') --bin nc
        $env:PATH = (Join-Path (Split-Path -Parent $here) 'nomancry\target\release') + ';' + $env:PATH
    }
}

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw 'Python 3 is required (standard library only).' }

$argsList = @('showcase.py')
if ($Keep) { $argsList += '--keep' }
if ($NoBrowser) { $argsList += '--no-browser' }
if ($NoPolicy) { $argsList += '--no-policy' }

& python @argsList
exit $LASTEXITCODE
