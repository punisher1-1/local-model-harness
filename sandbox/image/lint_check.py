"""Lint PowerShell, shell and Python scripts inside the python_run sandbox.

    from lint_check import powershell_lint, shell_lint, python_lint
    powershell_lint({"Fix-Cert.ps1": script})
    powershell_lint({"Report.ps1": script}, version="7.0")
    shell_lint({"backup.sh": script})

Each call writes the files to a fresh folder, checks them without running them and prints
a labeled report that starts with PASS or FAIL. It returns True on PASS. A PASS is not a
test: it does not show that a script does the right thing, or that a cmdlet from a module
such as ActiveDirectory or Microsoft.Graph exists.
"""
import json

from iac_check import _report, _run, _write

# Style opinions, or rules with known false alarms. Reported, but not a reason to fail.
POWERSHELL_NOTES = {"PSAvoidUsingWriteHost", "PSUseSingularNouns", "PSReviewUnusedParameter",
                    "PSUseShouldProcessForStateChangingFunctions"}
POWERSHELL_VERSIONS = ("5.1", "7.0")
BOM_HINT = ("Windows PowerShell 5.1 garbles non-ASCII characters (long dashes, curly quotes) in a file saved "
            "without a BOM. Replace them with plain ASCII.")
NOT_TESTED = "Lint only: the script was not run."


def _require(files, *suffixes):
    """A file the linter would skip must not count as a pass."""
    if isinstance(files, dict):
        wrong = [str(n) for n in files if not str(n).lower().endswith(suffixes)]
        if wrong:
            raise ValueError(f"File names must end in {' or '.join(suffixes)}: {', '.join(wrong)}")


def powershell_lint(files, version="5.1"):
    """Run PSScriptAnalyzer. version is the PowerShell the script must run on: '5.1'
    (Windows PowerShell, what Windows and Intune use) or '7.0'."""
    if version not in POWERSHELL_VERSIONS:
        raise ValueError(f"version must be one of {', '.join(POWERSHELL_VERSIONS)}")
    _require(files, ".ps1", ".psm1", ".psd1")
    root = _write(files)
    title = f"POWERSHELL LINT (for PowerShell {version})"
    code, out = _run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
                      "/opt/powershell/powershell_lint.ps1", "-Path", str(root), "-Version", version], root)
    try:
        findings = json.loads(out) if code == 0 else None
    except ValueError:
        findings = None
    if not isinstance(findings, list):
        return _report(title, False, "The linter itself failed, so the script was not checked.\n" + out)
    problems, notes = [], [NOT_TESTED]
    for f in findings:
        where = f["file"] + (f":{f['line']}" if f["line"] else "")
        line = f"{where}: {f['severity']} {f['rule']}: {f['message']}"
        (notes if f["severity"] == "Information" or f["rule"] in POWERSHELL_NOTES else problems).append(line)
        if f["rule"] == "PSUseBOMForUnicodeEncodedFile" and BOM_HINT not in notes:
            notes.append(BOM_HINT)
    return _report(title, not problems, "\n".join(problems), notes)


def shell_lint(files):
    """Run shellcheck. Errors and warnings fail. Files without a #! line are read as bash."""
    root = _write(files)
    plain = [n for n, text in files.items() if not text.lstrip("\n").startswith("#!")]
    ok, reports = True, []
    for names, extra in (([n for n in files if n not in plain], []), (plain, ["--shell=bash"])):
        if names:
            code, out = _run(["shellcheck", "--norc", "--format=gcc", "--severity=warning", *extra, "--", *names], root)
            ok = ok and code == 0
            reports.append(out)
    return _report("SHELL LINT", ok, "\n".join(r for r in reports if r), [NOT_TESTED])


def python_lint(files):
    """Run ruff for syntax errors, undefined names and likely bugs, not style."""
    _require(files, ".py")
    root = _write(files)
    code, out = _run(["ruff", "check", "--isolated", "--no-cache", "--output-format=concise",
                      "--select=E9,F,B", "."], root)
    return _report("PYTHON LINT", code == 0, "" if code == 0 else out, [NOT_TESTED])
