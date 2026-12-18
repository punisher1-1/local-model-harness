# Run PSScriptAnalyzer on every PowerShell file under -Path and print the findings as a
# JSON array. Called by lint_check.py. The scripts are only parsed, never executed.
param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$PSStyle.OutputRendering = 'PlainText'
Import-Module "$PSHOME/Modules/PSScriptAnalyzer/PSScriptAnalyzer.psd1"

# PowerShell 7 does the parsing, so syntax that Windows PowerShell 5.1 rejects
# (??, ternaries, &&) is only caught by this rule.
$settings = @{ Rules = @{ PSUseCompatibleSyntax = @{ Enable = $true; TargetVersions = @($Version) } } }
if ($Version -eq '5.1') {
    # Windows 10 with Windows PowerShell 5.1: catches commands and parameters added later.
    $settings.Rules.PSUseCompatibleCommands = @{
        Enable = $true
        # A trimmed set that fits the sandbox's memory limit; see the Dockerfile.
        ProfileDirPath = '/opt/powershell/lint-profiles'
        TargetProfiles = @('win-48_x64_10.0.17763.0_5.1.17763.316_x64_4.0.30319.42000_framework')
    }
}
$root = (Resolve-Path $Path).Path
$findings = foreach ($file in Get-ChildItem -LiteralPath $root -Recurse -File -Include *.ps1, *.psm1, *.psd1) {
    Invoke-ScriptAnalyzer -Path $file.FullName -Settings $settings | ForEach-Object {
        [ordered]@{
            file = [IO.Path]::GetRelativePath($root, $file.FullName)
            line = $_.Line; rule = $_.RuleName; severity = "$($_.Severity)"; message = $_.Message
        }
    }
}
ConvertTo-Json -InputObject @($findings) -Compress
