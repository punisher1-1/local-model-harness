"""Validate Terraform and Ansible code inside the python_run sandbox.

    from iac_check import terraform_validate, ansible_lint
    terraform_validate({"main.tf": main_tf})
    ansible_lint({"site.yml": playbook, "roles/harden/tasks/main.yml": tasks})

Each call writes the files to a fresh folder, runs the tools and prints a labeled
report that starts with PASS or FAIL. It returns True on PASS. Runs have no network, so
Terraform can use only the providers baked into the image (terraform_providers() lists
them) and local modules; ansible-lint can use only the baked-in collections.
"""
import os
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

PLUGIN_CACHE = Path("/opt/terraform/plugin-cache")
TOOL_TIMEOUT = 25
REPORT_CHARS = 6000

MODULE_HINT = ("Registry and Git modules cannot be downloaded here (no network). To validate the rest, "
               "replace the module block with the resources it would create, or with a local module "
               "(source = \"./modules/name\") included in the files.")


def terraform_providers():
    """Map 'namespace/type' to the provider versions available offline."""
    found = {}
    for version_dir in PLUGIN_CACHE.glob("*/*/*/*"):
        if version_dir.is_dir():
            name = f"{version_dir.parent.parent.name}/{version_dir.parent.name}"
            found.setdefault(name, []).append(version_dir.name)
    return {name: sorted(versions) for name, versions in sorted(found.items())}


def _write(files):
    if not isinstance(files, dict) or not files:
        raise ValueError("Pass a dict of {relative path: file text}.")
    root = Path(tempfile.mkdtemp(prefix="iac-", dir="/work" if os.path.isdir("/work") else None))
    for name, text in files.items():
        parts = PurePosixPath(str(name)).parts
        if not parts or parts[0] == "/" or ".." in parts:
            raise ValueError(f"Use a relative path without '..': {name!r}")
        if not isinstance(text, str):
            raise ValueError(f"File text must be a string: {name!r}")
        path = root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text.lstrip("\n"))  # a triple-quoted string's first newline is not content
    return root


def _run(command, cwd):
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=TOOL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return None, f"{command[0]} timed out after {TOOL_TIMEOUT} s"
    except FileNotFoundError:
        return None, f"{command[0]} is not installed in this sandbox image"
    return done.returncode, "\n".join(s for s in (done.stdout.strip(), done.stderr.strip()) if s)


def _clip(text):
    return text if len(text) <= REPORT_CHARS else text[:REPORT_CHARS] + f"\n[... {len(text) - REPORT_CHARS} more characters]"


def _report(title, ok, body, notes=()):
    print(f"{title}: {'PASS' if ok else 'FAIL'}")
    if body:
        print(_clip(body))
    for note in notes:
        print("NOTE: " + note)
    print()
    return ok


def terraform_validate(files):
    """Run terraform init (offline) and terraform validate. Prints the report; returns True on PASS."""
    root = _write(files)
    code, out = _run(["terraform", "init", "-backend=false", "-input=false", "-no-color"], root)
    if code != 0:
        notes = []
        if "module" in out.lower() and ("download" in out.lower() or "not installed" in out.lower()
                                        or "registry" in out.lower()):
            notes.append(MODULE_HINT)
        if "provider" in out.lower():
            available = ", ".join(f"{n} {'/'.join(v)}" for n, v in terraform_providers().items())
            notes.append("Providers available offline: " + (available or "none") +
                         ". Adjust version constraints to one of these.")
        return _report("TERRAFORM INIT", False, out, notes)
    code, out = _run(["terraform", "validate", "-no-color"], root)
    ok = code == 0
    _, fmt = _run(["terraform", "fmt", "-check", "-list=true", "-recursive", "-no-color"], root)
    notes = [f"terraform fmt would reformat: {', '.join(fmt.split())}"] if ok and fmt.strip() else []
    return _report("TERRAFORM VALIDATE", ok, out, notes)


def ansible_lint(files, profile=None):
    """Run ansible-lint offline on the files. Prints the report; returns True on PASS.

    profile: None runs every default rule; 'min' or 'basic' limits it to syntax and
    likely bugs, ignoring style rules.
    """
    root = _write(files)
    # --strict: the rule that checks module arguments (a missing required one fails at
    # run time) is still marked experimental, so without it that finding is only a warning.
    command = ["ansible-lint", "--offline", "--strict", "--nocolor", "-f", "pep8"]
    if profile:
        command += ["--profile", str(profile)]
    code, out = _run(command, root)
    return _report("ANSIBLE-LINT" + (f" (profile {profile})" if profile else ""), code == 0, out)
