"""Build step: cut PSScriptAnalyzer's platform profiles down to what the command check uses.

    python trim_profiles.py <bundled profiles folder> <output folder>

PSUseCompatibleCommands loads every profile in its folder. The 13 bundled ones are mostly
.NET type listings, which only a different rule reads, and loading them needs more than the
sandbox's 512 MB. Keep Windows PowerShell 5.1 to check against and 7.0 so the rule knows
what was added later, both without the type listings. The names alone of the 5.1 types go to
types.txt, so lint_check can tell a Windows-only type from a made-up one.
"""
import json
import sys
from pathlib import Path

KEEP = ("win-48_x64_10.0.17763.0_5.1.17763.316_x64_4.0.30319.42000_framework.json",
        "win-4_x64_10.0.18362.0_7.0.0_x64_3.1.2_core.json")

source, target = Path(sys.argv[1]), Path(sys.argv[2])
target.mkdir(parents=True)
for name in KEEP:
    profile = json.loads((source / name).read_text(encoding="utf-8-sig"))
    if name == KEEP[0]:
        types = {f"{namespace}.{type_name}" for assembly in profile["Runtime"]["Types"]["Assemblies"].values()
                 for namespace, members in (assembly.get("Types") or {}).items() for type_name in members}
        if "System.Security.Cryptography.X509Certificates.OpenFlags" not in types:
            sys.exit("the profile's type listing is not in the expected form")
        # Short names such as [adsi] and [wmi], which PowerShell on Linux does not have.
        accelerators = {a.lower() for a in profile["Runtime"]["Types"].get("TypeAccelerators") or {}}
        if not {"adsi", "wmi"} <= accelerators:
            sys.exit("the profile's type accelerators are not in the expected form")
        types |= accelerators
        (target / "types.txt").write_text("\n".join(sorted(types)))
    profile["Runtime"]["Types"]["Assemblies"] = {}
    (target / name).write_text(json.dumps(profile))
