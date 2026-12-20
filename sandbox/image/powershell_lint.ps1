# Run PSScriptAnalyzer on every PowerShell file under -Path and print the findings as a
# JSON array, plus the .NET types a script names that PowerShell here cannot find (severity
# "Type"; lint_check.py compares those with the Windows list) and certificate paths that use
# the display name Personal. Called by lint_check.py. The scripts are only parsed, never executed.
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
function Find-UnknownType($TypeName) {
    # Yields the names that do not resolve; looks inside arrays and generics.
    if ($TypeName.GetReflectionType()) { return }
    if ($TypeName -is [Management.Automation.Language.ArrayTypeName]) {
        Find-UnknownType $TypeName.ElementType
    } elseif ($TypeName -is [Management.Automation.Language.GenericTypeName]) {
        $name = "$($TypeName.TypeName.FullName)``$($TypeName.GenericArguments.Count)"
        if (-not ($name -as [type])) { $name }
        foreach ($argument in $TypeName.GenericArguments) { Find-UnknownType $argument }
    } else { $TypeName.FullName }
}

function Get-TypeFinding($File, $Relative) {
    $ast = [Management.Automation.Language.Parser]::ParseFile($File, [ref]$null, [ref]$null)
    $text = $ast.Extent.Text
    $usings = @($ast.UsingStatements | Where-Object UsingStatementKind -EQ 'Namespace' | ForEach-Object { $_.Name.Value })
    $uses = @(
        $ast.FindAll({ $args[0] -is [Management.Automation.Language.TypeExpressionAst] -or
                       $args[0] -is [Management.Automation.Language.TypeConstraintAst] }, $true) |
            ForEach-Object { foreach ($n in Find-UnknownType $_.TypeName) { @{ name = $n; line = $_.Extent.StartLineNumber } } }
        # New-Object Some.Type / New-Object -TypeName Some.Type
        $ast.FindAll({ $args[0] -is [Management.Automation.Language.CommandAst] -and $args[0].GetCommandName() -eq 'New-Object' }, $true) |
            ForEach-Object {
                $bound = [Management.Automation.Language.StaticParameterBinder]::BindCommand($_).BoundParameters
                $n = if ($bound.ContainsKey('TypeName')) { $bound['TypeName'].ConstantValue }
                if ($n -is [string] -and -not ($n -as [type])) { @{ name = $n; line = $_.Extent.StartLineNumber } }
            }
    )
    $seen = @{}
    foreach ($use in $uses) {
        $last = [regex]::Escape(($use.name -split '[.+]')[-1])
        # [ordered] is syntax. Skip types the script defines itself, in PowerShell or through Add-Type.
        if ($seen[$use.name] -or $use.name -eq 'ordered' -or
            $text -match "\b(class|struct|enum|interface|delegate)\s+$last\b" -or
            $text -match "Add-Type\b[^\r\n]*-Name\s+['`"]?$last\b") { continue }
        $seen[$use.name] = $true
        if ($usings | Where-Object { "$_.$($use.name)" -as [type] }) { continue }
        [ordered]@{
            file = $Relative; line = $use.line; rule = 'UnknownType'; severity = 'Type'; message = $use.name
            namespaces = $usings
        }
    }
}

function Get-CertStoreFinding($File, $Relative) {
    # Windows displays the store My as "Personal", so Cert:\LocalMachine\Personal looks right but
    # does not exist. Only strings that are such a path count, not comments or log messages.
    $ast = [Management.Automation.Language.Parser]::ParseFile($File, [ref]$null, [ref]$null)
    $ast.FindAll({ $args[0] -is [Management.Automation.Language.StringConstantExpressionAst] -or
                   $args[0] -is [Management.Automation.Language.ExpandableStringExpressionAst] }, $true) |
        Where-Object { $_.Value -match '^\s*(?:(?:Microsoft\.PowerShell\.Security\\)?Certificate::|Cert:)[\\/]*([^\\/]+)[\\/]+Personal(?:[\\/]|\s*$)' } |
        ForEach-Object {
            $null = $_.Value -match '[:\\/]([^:\\/]+)[\\/]+Personal(?:[\\/]|\s*$)'
            [ordered]@{
                file = $Relative; line = $_.Extent.StartLineNumber; rule = 'CertificateStoreName'; severity = 'Error'
                message = "The certificate store in '$($_.Value)' does not exist. Personal is only its display name; " +
                          "the real name is My. Use Cert:\$($Matches[1])\My."
            }
        }
}

$root = (Resolve-Path $Path).Path
$findings = foreach ($file in Get-ChildItem -LiteralPath $root -Recurse -File -Include *.ps1, *.psm1, *.psd1) {
    $relative = [IO.Path]::GetRelativePath($root, $file.FullName)
    Invoke-ScriptAnalyzer -Path $file.FullName -Settings $settings | ForEach-Object {
        [ordered]@{ file = $relative; line = $_.Line; rule = $_.RuleName; severity = "$($_.Severity)"; message = $_.Message }
    }
    Get-TypeFinding $file.FullName $relative
    Get-CertStoreFinding $file.FullName $relative
}
ConvertTo-Json -InputObject @($findings) -Compress -Depth 4
