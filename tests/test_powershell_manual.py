"""The PowerShell manual baked into the sandbox image, built here from a few small pages."""
import json
import os
import subprocess
import sys

import pytest

IMAGE = os.path.join(os.path.dirname(__file__), "..", "sandbox", "image")
sys.path.insert(0, IMAGE)
import build_manual  # noqa: E402
import powershell_manual as manual  # noqa: E402

REMOVE = """---
aliases:
  - del
  - rm
title: Remove-Item
---

# Remove-Item

## SYNOPSIS
Deletes items.

## SYNTAX

```
Remove-Item [-Path] <String[]> [-DeleteKey] [<CommonParameters>]
```

## EXAMPLES

### Example 1: Delete files

```powershell
# Not a heading
Remove-Item C:\\Test\\*.*
```

## PARAMETERS

### -DeleteKey

This is a dynamic parameter made available by the **Certificate**
provider. See [about_Certificate_Provider](../x.md).

```yaml
Type: System.Management.Automation.SwitchParameter
```

### -Path

Specifies a path. More text.

```yaml
Type: System.String[]
```
"""
CHILD = """---
title: Get-ChildItem
---
# Get-ChildItem
## SYNTAX
```
Get-ChildItem
```
## PARAMETERS

### -ExpiringInDays

> [!NOTE]
> This parameter is only available in the
> [Certificate](../about_Certificate_Provider.md) provider.

Filters.
"""
ABOUT = "---\ntitle: about_Certificate_Provider\n---\n# about\n## Find expired certificates\nUse it.\n## Other\nText.\n"
CERTS = "System.Security.Cryptography.X509Certificates"
PROFILE = {"Runtime": {"Types": {
    "TypeAccelerators": {"x509": {"Assembly": "a", "Type": CERTS + ".X509Certificate2"}},
    "Assemblies": {"a": {"Types": {
        CERTS: {"X509Certificate2": {"Instance": {
                    "Constructors": [[]], "Properties": {"NotAfter": {"Type": "System.DateTime"}},
                    "Methods": {"Verify": {"ReturnType": "System.Boolean", "OverloadParameters": [[]]}}}},
                "OpenFlags": {"IsEnum": True, "Static": {"Fields": {"ReadWrite": {"Type": "x"}}}}},
        "Vendor": {"List`2": {"Instance": {}}},
        "System.Collections.Generic": {"List`1": {"Static": {"NestedTypes": {"Enumerator": {"Instance": {}}}}}}}}}}}}


@pytest.fixture
def sources(tmp_path):
    docs = tmp_path / "docs"
    for name, text in (("M/Remove-Item.md", REMOVE), ("M/Get-ChildItem.md", CHILD),
                       ("S/About/about_Certificate_Provider.md", ABOUT)):
        (docs / name).parent.mkdir(parents=True, exist_ok=True)
        (docs / name).write_text(text)
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps(PROFILE), encoding="utf-8-sig")
    return docs, profile


@pytest.fixture
def ask(sources, tmp_path, monkeypatch, capsys):
    build_manual.build(*sources, tmp_path / "manual")
    monkeypatch.setattr(manual, "MANUAL", tmp_path / "manual")
    manual._index.cache_clear()
    yield lambda *args: (manual.powershell_help(*args), capsys.readouterr().out)
    manual._index.cache_clear()


def test_command_overview_lists_parameters_and_examples(ask):
    found, out = ask("remove-item")
    assert found and out.startswith("HELP Remove-Item: FOUND")
    assert "-DeleteKey <SwitchParameter> [only in the Certificate provider's drive]" in out
    assert "-Path <String[]> Specifies a path." in out and "# Delete files\n# Not a heading\nRemove-Item C:" in out


def test_one_parameter_by_alias_and_a_made_up_one(ask):
    found, out = ask("rm", "-deletekey")
    assert found and "dynamic parameter" in out and "../x.md" not in out
    found, out = ask("Remove-Item", "-DeleteKeys")
    assert not found and "no parameter -DeleteKeys" in out and "Similar: -DeleteKey" in out
    assert ask("Remove-Item", "-ErrorAction")[0]


def test_about_topic_can_be_searched(ask):
    found, out = ask("about_certificate_provider", "expired")
    assert found and "Find expired certificates" in out and "Other" not in out
    assert not ask("about_Certificate_Provider", "zebra")[0]


@pytest.mark.parametrize("name", ["X509Certificate2", "[x509]", CERTS + ".X509Certificate2"])
def test_type_members_by_any_name(ask, name):
    found, out = ask(name)
    assert found and "Verify() -> Boolean" in out and "NotAfter <DateTime>" in out


def test_a_made_up_method_is_not_found(ask):
    found, out = ask("X509Certificate2", "Delete")
    assert not found and "no method or property named Delete" in out and "Verify" in out
    assert ask("OpenFlags", "ReadWrite")[0]


def test_dotnet_types_come_before_others_with_the_same_name(ask):
    found, out = ask("List")
    assert found and out.startswith("HELP [System.Collections.Generic.List`1]") and "other types with this name: Vendor.List`2" in out


def test_unknown_names_are_called_unconfirmed_not_wrong(ask):
    found, out = ask("Get-ADUser")
    assert not found and "not covered: tell the user it is unconfirmed" in out


def test_provider_parameters_for_the_linter(ask):
    assert manual.provider_parameter("Remove-Item", "DeleteKey") == "Certificate"
    assert manual.provider_parameter("Get-ChildItem", "expiringindays") == "Certificate"
    assert manual.provider_parameter("Remove-Item", "Path") is None


def test_the_build_refuses_docs_that_do_not_match(sources, tmp_path):
    docs, profile = sources

    def run(checksum):
        return subprocess.run([sys.executable, os.path.join(IMAGE, "build_manual.py"), docs, checksum, profile, tmp_path / "out"],
                              capture_output=True, text=True)
    bad = run("0" * 64)
    assert bad.returncode and build_manual.checksum(docs) in bad.stderr
    assert run(build_manual.checksum(docs)).returncode == 0
