# Windows PowerShell 5.1+.
param([string]$Local, [string]$App, [string]$Runtime, [switch]$NoDesktop)
& {
    $ErrorActionPreference = 'Stop'
    $source = 'https://github.com/SpielSoft/codex-discord.git'
    if ($Local) { $source = (Resolve-Path -LiteralPath $Local).ProviderPath }

    $cli = $env:CODEX_DISCORD_CODEX
    if (!$cli) { $cli = (Get-Command codex -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source }
    if (!$cli) { $cli = $Runtime }
    $bundled = $null
    $store = $false
    if (!$App -and !$Runtime -and (!$NoDesktop -or !$cli)) {
        # The Appx module can be discoverable but unusable in PowerShell Core.
        $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $location = & $shell -NoProfile -NonInteractive -Command 'Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty InstallLocation'
        if ($location) {
            $base = Join-Path $location 'app'
            $bundled = Join-Path $base 'resources\codex.exe'
            if (!$cli -and !(Test-Path -LiteralPath (Join-Path $base 'ChatGPT.exe')) -and
                (Test-Path -LiteralPath (Join-Path $base 'Codex.exe')) -and (Test-Path -LiteralPath $bundled)) {
                $cli = $bundled
            }
            # Leave version selection to the launcher's Store preflight.
            $store = !$NoDesktop
        }
    }
    if (!$cli -and $bundled -and (Test-Path -LiteralPath $bundled)) {
        # The package is readable but Windows can deny direct execution.
        # Load the native module even when a parent supplied another PSModulePath.
        Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility') -Scope Local
        $digest = (Get-FileHash -LiteralPath $bundled -Algorithm SHA256).Hash
        $cache = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin'
        foreach ($build in Get-ChildItem -LiteralPath $cache -Directory -ErrorAction SilentlyContinue) {
            if ($build.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
            $candidate = Get-Item -LiteralPath (Join-Path $build.FullName 'codex.exe') -ErrorAction SilentlyContinue
            if (!$candidate -or $candidate.PSIsContainer -or ($candidate.Attributes -band [IO.FileAttributes]::ReparsePoint)) { continue }
            if ($digest -and (Get-FileHash -LiteralPath $candidate.FullName -Algorithm SHA256 -ErrorAction SilentlyContinue).Hash -eq $digest) {
                $cli = $candidate.FullName
                break
            }
        }
    }
    if (!$cli) { throw 'Cannot find Codex. Set CODEX_DISCORD_CODEX to the absolute CLI path.' }

    $root = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python'
    $py = $null
    foreach ($candidate in $env:CODEX_DISCORD_PYTHON, "$root\python.exe", "$root\bin\python.exe", 'python.exe', 'python3.exe', 'py.exe') {
        if (!$candidate) { continue }
        $cmd = Get-Command $candidate -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (!$cmd -or $cmd.Source -like '*\Microsoft\WindowsApps\python*.exe') { continue }
        $flags = @()
        if ($candidate -eq 'py.exe') { $flags += '-3' }
        try {
            & $cmd.Source @flags -I -B -c 'import ensurepip, sys, venv; sys.exit(sys.version_info < (3, 11))' 2>$null
            if ($LASTEXITCODE -eq 0) { $py = $cmd.Source; break }
        } catch { continue }
    }
    if (!$py) { throw 'No Python 3.11+ with venv and ensurepip. Open Desktop to provision its runtime, or set CODEX_DISCORD_PYTHON to a compatible interpreter.' }

    $pluginError = 'Codex plugin command failed. Check Codex version and marketplace settings.'
    function Invoke-Plugin {
        $output = & $cli plugin @args --json
        $json = $output -join [Environment]::NewLine
        if ($LASTEXITCODE -ne 0 -or !$json.TrimStart().StartsWith('{')) { throw $pluginError }
        try { return ($json | ConvertFrom-Json) } catch { throw $pluginError }
    }
    $encoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        # Codex itself rejects a marketplace registered to a different source.
        $market = Invoke-Plugin marketplace add $source
        if ($market.marketplaceName -isnot [string] -or $market.marketplaceName -cne 'codex-discord') { throw $pluginError }
        $result = Invoke-Plugin add 'codex-discord@codex-discord'
        if ($result.pluginId -isnot [string] -or $result.pluginId -cne 'codex-discord@codex-discord' -or
            $result.installedPath -isnot [string] -or ![IO.Path]::IsPathRooted($result.installedPath)) { throw $pluginError }
        $setup = Join-Path $result.installedPath 'setup_bridge.py'
        if (!(Test-Path -LiteralPath $setup)) { throw 'Missing installer. Upgrade the codex-discord marketplace and try again.' }
        $options = @('--codex', $cli)
        if ($store) { $options += '--store' }
        if ($App) { $options += @('--app', $App) }
        if ($Runtime) { $options += @('--runtime', $Runtime) }
        if ($NoDesktop) { $options += '--no-desktop' }
        & $py @flags -I -B $setup @options
        if ($LASTEXITCODE -ne 0) { throw 'Bridge setup failed. See the diagnostic above.' }
    } finally {
        [Console]::OutputEncoding = $encoding
    }
}
