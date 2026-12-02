"""iac_check (baked into the sandbox image) with the tools faked.

The real Terraform and ansible-lint runs are covered by sandbox/selftest.py on the
sandbox host; these tests cover file handling and the reports the model reads.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "sandbox", "image"))
import iac_check  # noqa: E402


@pytest.fixture
def calls(monkeypatch, tmp_path):
    monkeypatch.setattr(iac_check.tempfile, "mkdtemp", lambda **_: str(tmp_path / "proj"))
    (tmp_path / "proj").mkdir()
    seen, replies = [], []

    def fake(command, cwd):
        seen.append((command, cwd))
        return replies.pop(0)
    monkeypatch.setattr(iac_check, "_run", fake)
    return seen, replies, tmp_path / "proj"


def test_files_are_written_under_the_project_and_unsafe_paths_refused(calls):
    seen, replies, proj = calls
    replies += [(0, "ok"), (0, ""), (0, "")]
    assert iac_check.terraform_validate({"main.tf": "\nresource {}\n", "modules/net/main.tf": "x"})
    assert (proj / "main.tf").read_text() == "resource {}\n"
    assert (proj / "modules" / "net" / "main.tf").read_text() == "x"
    for bad in [{"/etc/x.tf": "x"}, {"../x.tf": "x"}, {"a/../../x": "x"}, {}, {"a.tf": 1}, "main.tf"]:
        with pytest.raises(ValueError):
            iac_check.terraform_validate(bad)


def test_terraform_reports_init_failures_with_hints(calls, capsys, monkeypatch):
    seen, replies, _ = calls
    monkeypatch.setattr(iac_check, "terraform_providers", lambda: {"hashicorp/aws": ["5.100.0", "6.74.0"]})
    replies.append((1, "Error: Failed to download module from registry"))
    assert not iac_check.terraform_validate({"main.tf": "module {}"})
    out = capsys.readouterr().out
    assert out.startswith("TERRAFORM INIT: FAIL") and "Registry and Git modules cannot be downloaded" in out
    replies.append((1, "Error: Failed to query available provider packages"))
    iac_check.terraform_validate({"main.tf": "x"})
    assert "hashicorp/aws 5.100.0/6.74.0" in capsys.readouterr().out
    assert seen[0][0][:2] == ["terraform", "init"] and len(seen) == 2  # validate never ran


def test_terraform_validate_and_fmt_results(calls, capsys):
    seen, replies, _ = calls
    replies += [(0, "ok"), (1, "Error: Call to unknown function"), (0, "")]
    assert not iac_check.terraform_validate({"main.tf": "x"})
    assert capsys.readouterr().out.startswith("TERRAFORM VALIDATE: FAIL\nError: Call to unknown function")
    replies += [(0, "ok"), (0, "Success!"), (3, "main.tf")]
    assert iac_check.terraform_validate({"main.tf": "x"})
    assert "NOTE: terraform fmt would reformat: main.tf" in capsys.readouterr().out


def test_ansible_lint_is_offline_strict_and_profile_optional(calls, capsys):
    seen, replies, _ = calls
    replies += [(2, "site.yml:4: args[module]: missing required arguments: state"), (0, "")]
    assert not iac_check.ansible_lint({"site.yml": "- hosts: all"})
    assert capsys.readouterr().out.startswith("ANSIBLE-LINT: FAIL\nsite.yml:4: args[module]")
    assert iac_check.ansible_lint({"site.yml": "- hosts: all"}, profile="basic")
    first, second = seen[0][0], seen[1][0]
    assert {"--offline", "--strict"} <= set(first) and "--profile" not in first
    assert second[-2:] == ["--profile", "basic"]


def test_long_reports_are_clipped():
    text = "x" * (iac_check.REPORT_CHARS + 50)
    assert iac_check._clip(text).endswith("[... 50 more characters]")
