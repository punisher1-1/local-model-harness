"""lint_check (baked into the sandbox image) with the linters faked.

Real PSScriptAnalyzer, shellcheck and ruff runs are covered by sandbox/selftest.py on the
sandbox host; these tests cover what counts as a failure and the reports the model reads.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sandbox", "image"))
import iac_check  # noqa: E402
import lint_check  # noqa: E402


@pytest.fixture
def calls(monkeypatch, tmp_path):
    folders = iter(range(100))

    def folder(**_):
        path = tmp_path / str(next(folders))
        path.mkdir()
        return str(path)
    monkeypatch.setattr(iac_check.tempfile, "mkdtemp", folder)
    seen, replies = [], []

    def fake(command, cwd):
        seen.append(command)
        return replies.pop(0)
    monkeypatch.setattr(lint_check, "_run", fake)
    return seen, replies


def finding(rule, severity, line=1):
    return {"file": "a.ps1", "line": line, "rule": rule, "severity": severity, "message": "why"}


@pytest.mark.parametrize("severity", ["Warning", "Error", "ParseError"])
def test_powershell_problems_fail(calls, capsys, severity):
    calls[1].append((0, json.dumps([finding("SomeRule", severity, 7)])))
    assert not lint_check.powershell_lint({"a.ps1": "x"})
    out = capsys.readouterr().out
    assert out.startswith(f"POWERSHELL LINT (for PowerShell 5.1): FAIL\na.ps1:7: {severity} SomeRule: why")


def test_powershell_style_findings_are_notes_not_failures(calls, capsys):
    calls[1].append((0, json.dumps([finding("PSAvoidUsingWriteHost", "Warning"), finding("X", "Information")])))
    assert lint_check.powershell_lint({"a.ps1": "x"})
    out = capsys.readouterr().out
    assert "5.1): PASS" in out and "NOTE: a.ps1:1: Warning PSAvoidUsingWriteHost" in out
    assert "NOTE: Lint only: the script was not run." in out


def test_non_ascii_text_fails_with_a_fix_the_model_can_make(calls, capsys):
    calls[1].append((0, json.dumps([finding("PSUseBOMForUnicodeEncodedFile", "Warning", None)])))
    assert not lint_check.powershell_lint({"a.ps1": "x"})
    out = capsys.readouterr().out
    assert "a.ps1: Warning PSUseBOM" in out and "Replace them with plain ASCII" in out


@pytest.mark.parametrize("reply", [(1, "boom"), (None, "pwsh timed out after 25 s"), (0, ""), (0, "not json"), (0, "{}")])
def test_a_broken_linter_is_never_a_pass(calls, capsys, reply):
    calls[1].append(reply)
    assert not lint_check.powershell_lint({"a.ps1": "x"})
    assert "was not checked" in capsys.readouterr().out


def test_powershell_version_is_passed_and_checked(calls):
    seen, replies = calls
    replies += [(0, "[]"), (0, "[]")]
    lint_check.powershell_lint({"a.ps1": "x"})
    lint_check.powershell_lint({"a.ps1": "x"}, version="7.0")
    assert [c[-1] for c in seen] == ["5.1", "7.0"]
    with pytest.raises(ValueError):
        lint_check.powershell_lint({"a.ps1": "x"}, version="6")


def test_files_a_linter_would_skip_are_refused(calls):
    for lint, files in [(lint_check.powershell_lint, {"a.txt": "x"}), (lint_check.python_lint, {"a": "x"}),
                        (lint_check.powershell_lint, {}), (lint_check.shell_lint, {}), (lint_check.shell_lint, "echo"),
                        (lint_check.shell_lint, {"../a.sh": "x"})]:
        with pytest.raises(ValueError):
            lint(files)
    assert not calls[0]


def test_shell_files_without_a_shebang_are_read_as_bash(calls, capsys):
    seen, replies = calls
    replies += [(0, ""), (1, "b.sh:1:1: warning: w")]
    assert not lint_check.shell_lint({"a.sh": "\n#!/bin/sh\necho", "b.sh": "echo"})
    assert seen[0][-1] == "a.sh" and "--shell=bash" not in seen[0]
    assert seen[1][-1] == "b.sh" and "--shell=bash" in seen[1]
    assert capsys.readouterr().out.startswith("SHELL LINT: FAIL\nb.sh:1:1")


def test_python_lint_reports_findings(calls, capsys):
    calls[1].extend([(1, "a.py:1:7: F821 Undefined name"), (0, "All checks passed!")])
    assert not lint_check.python_lint({"a.py": "x"})
    assert lint_check.python_lint({"a.py": "x"})
    assert "F821" in capsys.readouterr().out
