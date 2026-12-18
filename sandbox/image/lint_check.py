"""Lint PowerShell, shell and Python scripts inside the python_run sandbox.

    from lint_check import powershell_lint, shell_lint, python_lint
    powershell_lint({"Fix-Cert.ps1": script})
    powershell_lint({"Report.ps1": script}, version="7.0")
    shell_lint({"backup.sh": script})

Each call writes the files to a fresh folder, checks them without running them and prints
a labeled report that starts with PASS or FAIL. It returns True on PASS. A PASS is not a
test: it does not show that a script does the right thing, or that a cmdlet from a module
such as ActiveDirectory or Microsoft.Graph exists. powershell_lint adds a CHECK line for each
.NET type whose name is probably wrong; that alone does not fail a script.
"""
import difflib
import json
import re
from pathlib import Path

from iac_check import _report, _run, _write
from powershell_manual import provider_parameter

# Style opinions, or rules with known false alarms. Reported, but not a reason to fail.
POWERSHELL_NOTES = {"PSAvoidUsingWriteHost", "PSUseSingularNouns", "PSReviewUnusedParameter",
                    "PSUseShouldProcessForStateChangingFunctions"}
POWERSHELL_VERSIONS = ("5.1", "7.0")
BOM_HINT = ("Windows PowerShell 5.1 garbles non-ASCII characters (long dashes, curly quotes) in a file saved "
            "without a BOM. Replace them with plain ASCII.")
WINDOWS_TYPES = Path("/opt/powershell/lint-profiles/types.txt")  # written by trim_profiles.py
# The model repeats what it reads here, so the limits are stated in the report itself.
NOT_TESTED = ("The script was not run. Lint does not confirm that its cmdlets, parameters, methods or paths exist, "
              "or that it works.")
LABEL = 'Label the script "lint passed, not tested" and claim no more than that.'


def _limits(ok):
    return [NOT_TESTED, LABEL] if ok else [NOT_TESTED]


def _type_checks(findings):
    """(CHECK lines, notes) for types that neither PowerShell here nor the Windows list has.

    CHECK is for a name that is probably wrong. A type from a namespace the list does not
    cover gets a note instead, so that the model does not "correct" a valid name.
    """
    if not findings:
        return [], []
    names = WINDOWS_TYPES.read_text().splitlines()
    known = {n.lower() for n in names}
    by_namespace = {}
    for n in names:
        by_namespace.setdefault(n.rpartition(".")[0].lower(), []).append(n)
    checks, notes = [], []
    for f in findings:
        name, where = f["message"], f"{f['file']}:{f['line']}"
        if any((prefix + name).lower() in known for prefix in ("", "System.", *(n + "." for n in f["namespaces"]))):
            continue
        namespace, _, short = name.rpartition(".")
        full = next((n for n in (namespace, "System." + namespace) if n.lower() in by_namespace), "") if namespace else ""
        if full:
            siblings = {n.rpartition(".")[2].lower(): n for n in by_namespace[full.lower()]}
            close = [siblings[c] for c in difflib.get_close_matches(short.lower(), siblings, 3)]
            checks.append(f"CHECK: {where}: type [{name}] not found in {full}, so the name is probably wrong."
                          + (f" Similar: {', '.join(close)}." if close else ""))
        elif namespace or any(n.lower() not in by_namespace for n in f["namespaces"]):
            notes.append(f"{where}: could not confirm type [{name}]. That is normal for types from a module or an "
                         "assembly loaded with Add-Type, so do not change it for this reason alone.")
        else:
            checks.append(f"CHECK: {where}: type [{name}] not found. Use the full name with its namespace, "
                          "or correct it.")
    return checks, notes


def _provider_note(finding):
    """A note for a parameter that a provider adds, such as Remove-Item -DeleteKey on Cert:.

    PSUseCompatibleCommands reports these as missing from 5.1, because its list was recorded
    outside those drives. Failing them would push the model away from correct code.
    """
    match = re.match(r"The parameter '([^']+)' is not available for command '([^']+)'", finding["message"])
    if finding["rule"] != "PSUseCompatibleCommands" or not match:
        return None
    provider = provider_parameter(match.group(2), match.group(1))
    return provider and (f"{match.group(2)} -{match.group(1)} is valid in 5.1, but only on a path in the "
                         f"{provider} provider's drive.")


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
    problems = []
    checks, notes = _type_checks([f for f in findings if f["severity"] == "Type"])
    for f in findings:
        if f["severity"] == "Type":
            continue
        if note := _provider_note(f):
            notes.append(f"{f['file']}:{f['line']}: {note}")
            continue
        where = f["file"] + (f":{f['line']}" if f["line"] else "")
        line = f"{where}: {f['severity']} {f['rule']}: {f['message']}"
        (notes if f["severity"] == "Information" or f["rule"] in POWERSHELL_NOTES else problems).append(line)
        if f["rule"] == "PSUseBOMForUnicodeEncodedFile" and BOM_HINT not in notes:
            notes.append(BOM_HINT)
    return _report(title, not problems, "\n".join(problems + checks), notes + _limits(not problems))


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
    return _report("SHELL LINT", ok, "\n".join(r for r in reports if r), _limits(ok))


def python_lint(files):
    """Run ruff for syntax errors, undefined names and likely bugs, not style."""
    _require(files, ".py")
    root = _write(files)
    code, out = _run(["ruff", "check", "--isolated", "--no-cache", "--output-format=concise",
                      "--select=E9,F,B", "."], root)
    return _report("PYTHON LINT", code == 0, "" if code == 0 else out, _limits(code == 0))
