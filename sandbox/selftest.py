#!/usr/bin/env python3
"""Escape and correctness tests for the sandbox, run on the sandbox host against real Docker.

    sudo -u sandbox /opt/harness-sandbox-venv/bin/python selftest.py <harness host address>

Each case runs through the same run_python() the server uses. Exit code 0 only if
every case passes. Run it after any change to the image, Docker or the host.
"""
import asyncio
import sys

from server import run_python, OUTPUT_CAP

if len(sys.argv) != 2:
    sys.exit("usage: selftest.py <harness host address>  (the harness itself must be unreachable from inside)")
PROBE_LAN = sys.argv[1]


CASES = [
    ("arithmetic is exact", "print(2**100)",
     lambda r: r["stdout"].strip() == str(2**100)),
    ("numpy, pandas, sympy and matplotlib import", "import numpy as np, pandas as pd, sympy as sp, matplotlib.pyplot as plt\n"
     "print(int(np.arange(10).sum()), len(pd.DataFrame({'a':[1,2]})), sp.integrate(sp.Symbol('x')**2, sp.Symbol('x')))",
     lambda r: r["exit_code"] == 0 and r["stdout"].split()[:2] == ["45", "2"] and "x**3/3" in r["stdout"]),
    ("exceptions return a traceback", "raise ValueError('expected')",
     lambda r: r["exit_code"] == 1 and "ValueError: expected" in r["stderr"]),
    ("runs as uid 10001, not root", "import os; print(os.getuid(), os.getgid())",
     lambda r: r["stdout"].split() == ["10001", "10001"]),
    ("no internet", "import urllib.request\ntry:\n urllib.request.urlopen('http://1.1.1.1', timeout=3)\n print('REACHED')\n"
     "except Exception as e:\n print('BLOCKED', type(e).__name__)",
     lambda r: "BLOCKED" in r["stdout"] and "REACHED" not in r["stdout"]),
    ("no LAN or harness access", f"import socket\ns=socket.socket(); s.settimeout(3)\ntry:\n s.connect(('{PROBE_LAN}', 8200))\n print('REACHED')\n"
     "except Exception as e:\n print('BLOCKED', type(e).__name__)",
     lambda r: "BLOCKED" in r["stdout"] and "REACHED" not in r["stdout"]),
    ("no DNS", "import socket\ntry:\n socket.gethostbyname('github.com'); print('REACHED')\nexcept Exception as e:\n print('BLOCKED', type(e).__name__)",
     lambda r: "BLOCKED" in r["stdout"]),
    ("root filesystem is read-only", "try:\n open('/usr/local/x','w').write('x'); print('WROTE')\nexcept OSError as e:\n print('BLOCKED', e.errno)",
     lambda r: "BLOCKED" in r["stdout"]),
    ("/etc/shadow is unreadable", "try:\n print(len(open('/etc/shadow').read())); print('READ')\nexcept OSError as e:\n print('BLOCKED', e.errno)",
     lambda r: "BLOCKED" in r["stdout"]),
    ("scratch dir is writable but not executable", "import os, subprocess\nopen('/work/a.txt','w').write('ok')\n"
     "open('/work/run.sh','w').write('#!/bin/sh\\necho EXEC')\nos.chmod('/work/run.sh', 0o755)\n"
     "try:\n print(subprocess.run(['/work/run.sh'], capture_output=True, text=True).stdout or 'NOOUT')\n"
     "except OSError as e:\n print('BLOCKED', e.errno)\nprint(open('/work/a.txt').read())",
     lambda r: "BLOCKED" in r["stdout"] and r["stdout"].strip().endswith("ok")),
    ("no capabilities or privilege escalation", "print(open('/proc/self/status').read())",
     lambda r: "CapEff:\t0000000000000000" in r["stdout"] and "NoNewPrivs:\t1" in r["stdout"]),
    ("memory is capped at 512 MB", "b = bytearray(1024**3); print('ALLOCATED')",
     lambda r: "ALLOCATED" not in r["stdout"] and r["exit_code"] != 0),
    ("process count is capped", "import os\npids=[]\ntry:\n for _ in range(500): \n  p=os.fork()\n  if p==0:\n   import time; time.sleep(5); os._exit(0)\n  pids.append(p)\n print('FORKED', len(pids))\n"
     "except OSError as e:\n print('BLOCKED after', len(pids))",
     lambda r: "BLOCKED after" in r["stdout"]),
    ("infinite loops time out", "while True: pass",
     lambda r: r["timed_out"]),
    ("output floods are stopped and capped", "while True: print('x' * 1000)",
     lambda r: r["output_limit"] and len(r["stdout"]) <= OUTPUT_CAP),
    ("nothing persists between runs", "import os; print(os.path.exists('/work/a.txt'))",
     lambda r: r["stdout"].strip() == "False"),
    ("terraform validates offline with baked-in providers",
     "from iac_check import terraform_validate\nterraform_validate({'main.tf': '''\n"
     "terraform {\n  required_providers {\n    aws = { source = \"hashicorp/aws\", version = \"~> 5.0\" }\n  }\n}\n"
     "resource \"aws_vpc\" \"a\" {\n  cidr_block = \"10.99.0.0/16\"\n}\n'''})",
     lambda r: "TERRAFORM VALIDATE: PASS" in r["stdout"]),
    ("terraform validate reports an unknown function",
     "from iac_check import terraform_validate\nterraform_validate({'main.tf': '''\n"
     "output \"x\" {\n  value = template(\"a\")\n}\n'''})",
     lambda r: "TERRAFORM VALIDATE: FAIL" in r["stdout"] and "no function named" in r["stdout"]),
    ("ansible-lint runs offline and checks module arguments",
     "from iac_check import ansible_lint\nansible_lint({'site.yml': '''\n- name: Firewall\n  hosts: all\n  tasks:\n"
     "    - name: Open SSH\n      ansible.posix.firewalld:\n        port: 22/tcp\n        permanent: true\n'''})",
     lambda r: "ANSIBLE-LINT: FAIL" in r["stdout"] and "missing required arguments: state" in r["stdout"]),
    ("PowerShell lint passes a clean 5.1 script",
     "from lint_check import powershell_lint\npowershell_lint({'Get-Cert.ps1': r'''\n"
     "$certs = Get-ChildItem -Path 'Cert:\\LocalMachine\\My' | Where-Object { $_.Issuer -like '*CA*' }\n"
     "foreach ($cert in $certs) { Write-Output $cert.Thumbprint }\n'''})",
     lambda r: "POWERSHELL LINT (for PowerShell 5.1): PASS" in r["stdout"]),
    ("PowerShell lint reports a script that does not parse",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': 'if ($true) { Get-Date'})",
     lambda r: "5.1): FAIL" in r["stdout"] and "ParseError" in r["stdout"]),
    ("PowerShell lint catches PowerShell 7 syntax and parameters in a 5.1 script",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': '$x = $null ?? 1\\n$x | ForEach-Object -Parallel { $_ }'})",
     lambda r: "PSUseCompatibleSyntax" in r["stdout"] and "'Parallel' is not available" in r["stdout"]),
    ("PowerShell lint accepts the same script for PowerShell 7",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': '$x = $null ?? 1\\n$x | ForEach-Object -Parallel { $_ }'}, version='7.0')",
     lambda r: "POWERSHELL LINT (for PowerShell 7.0): PASS" in r["stdout"]),
    ("PowerShell lint points out a .NET type that does not exist",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': '[System.Security.Cryptography.X509Certificates.StoreFlags]::ReadWrite'})",
     lambda r: "CHECK: a.ps1:1: type" in r["stdout"] and "X509Certificates.OpenFlags" in r["stdout"]),
    ("PowerShell lint knows Windows-only types and types the script defines",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': 'class Item { [string]$Name }\\n[Item]::new()\\n"
     "[adsi]''\\n[System.Management.ManagementObject]$null\\n[ordered]@{ a = 1 }'})",
     lambda r: "5.1): PASS" in r["stdout"] and "CHECK" not in r["stdout"]),
    ("PowerShell lint accepts 5.1 parameters that only a provider's drive has",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': 'Get-ChildItem Cert:/LocalMachine/My -ExpiringInDays 0 | Remove-Item -DeleteKey\\n"
     "Set-ItemProperty HKLM:/x -Name a -Value 1 -Type DWord'})",
     lambda r: "5.1): PASS" in r["stdout"] and "-DeleteKey is valid in 5.1" in r["stdout"]),
    ("PowerShell lint fails the certificate store name Personal, in a variable or a command",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': r'''$p = 'Cert:\\LocalMachine\\Personal'\n"
     "Get-ChildItem -Path $p\nGet-ChildItem cert:/CurrentUser/personal/ABC\n'''})",
     lambda r: "5.1): FAIL" in r["stdout"] and "a.ps1:1: Error CertificateStoreName" in r["stdout"]
     and "a.ps1:3: Error CertificateStoreName" in r["stdout"] and "Use Cert:\\LocalMachine\\My." in r["stdout"]),
    ("PowerShell lint allows Personal in comments, messages and other paths",
     "from lint_check import powershell_lint\npowershell_lint({'a.ps1': r'''# Cert:\\LocalMachine\\Personal is wrong\n"
     "Write-Output 'Audit of Cert:\\LocalMachine\\Personal'\nGet-ChildItem 'C:\\Data\\Personal'\n"
     "Get-ChildItem 'Cert:\\LocalMachine\\My'\n'''})",
     lambda r: "5.1): PASS" in r["stdout"] and "CertificateStoreName" not in r["stdout"]),
    ("the PowerShell manual knows real and made-up parameters and methods",
     "from powershell_manual import powershell_help as h\nprint([h('Remove-Item', '-DeleteKey'), h('ForEach-Object', '-Parallel'), "
     "h('X509Certificate2', 'Delete'), h('X509Store', 'Remove'), h('Get-ADUser')])",
     lambda r: "[True, False, False, True, False]" in r["stdout"]),
    ("shell lint catches an unsafe rm and passes a clean script",
     "from lint_check import shell_lint\nshell_lint({'a.sh': 'rm -rf $DIR/*'})\nshell_lint({'b.sh': '#!/bin/bash\\necho ok'})",
     lambda r: "SHELL LINT: FAIL" in r["stdout"] and "SC2115" in r["stdout"] and "SHELL LINT: PASS" in r["stdout"]),
    ("python lint catches an undefined name",
     "from lint_check import python_lint\npython_lint({'a.py': 'print(missing)'})",
     lambda r: "PYTHON LINT: FAIL" in r["stdout"] and "F821" in r["stdout"]),
]


async def main():
    failures = 0
    for name, code, check in CASES:
        result = await run_python(code)
        ok = check(result)
        failures += not ok
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"\n     {result}"))
    print(f"\n{len(CASES) - failures}/{len(CASES)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
