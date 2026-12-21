# Windows PowerShell 5.1+.
param([string]$Local, [string]$App, [string]$Runtime, [switch]$NoDesktop)
& {
    $ErrorActionPreference = 'Stop'
    function Find-StoreRuntime([string]$Bundled) {
        # The private environment does not exist yet. Bootstrap from the same
        # verified set of binaries as bridge/windows_runtime.py.
        Import-Module (Join-Path $PSHOME 'Modules\Microsoft.PowerShell.Utility') -Scope Local
        $resources = Split-Path -LiteralPath $Bundled
        $names = 'codex.exe', 'codex-code-mode-host.exe', 'codex-command-runner.exe', 'codex-windows-sandbox-setup.exe'
        $hashes = @{}
        foreach ($name in $names) {
            $hashes[$name] = (Get-FileHash -LiteralPath (Join-Path $resources $name) -Algorithm SHA256).Hash
            if (!$hashes[$name]) { throw "Cannot verify the bundled $name." }
        }
        function Test-StoreBuild([string]$Folder) {
            foreach ($name in $names) {
                $item = Get-Item -LiteralPath (Join-Path $Folder $name) -ErrorAction SilentlyContinue
                if (!$item -or $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $false }
                if ((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256 -ErrorAction SilentlyContinue).Hash -ne $hashes[$name]) { return $false }
            }
            return $true
        }
        $cache = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\bin'
        $base = Join-Path $env:USERPROFILE '.codex-discord'
        $private = Join-Path $base 'runtimes'
        foreach ($root in $cache, $private) {
            foreach ($build in Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue) {
                if ($build.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
                if (Test-StoreBuild $build.FullName) { return (Join-Path $build.FullName 'codex.exe') }
            }
        }
        foreach ($folder in $base, $private) {
            $dir = [IO.Directory]::CreateDirectory($folder)
            if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected redirected runtime directory.' }
        }
        $id = $hashes['codex.exe'].ToLowerInvariant() + '-' + [Guid]::NewGuid().ToString('N')
        $target = Join-Path $private $id
        $null = New-Item -ItemType Directory -Path $target
        try {
            foreach ($name in $names) {
                [IO.File]::Copy((Join-Path $resources $name), (Join-Path $target $name))
            }
            if (!(Test-StoreBuild $target)) { throw 'Could not verify the private Codex runtime.' }
            return (Join-Path $target 'codex.exe')
        } catch {
            # Only the newly allocated build, never an existing environment.
            foreach ($name in $names) { [IO.File]::Delete((Join-Path $target $name)) }
            [IO.Directory]::Delete($target, $false)
            throw
        }
    }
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
        $location = & $shell -NoProfile -NonInteractive -Command 'Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue | Where-Object PackageFamilyName -eq ''OpenAI.Codex_2p2nqsd0c76g0'' | Select-Object -First 1 -ExpandProperty InstallLocation'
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
        $cli = Find-StoreRuntime $bundled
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
