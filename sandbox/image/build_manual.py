"""Build step: turn Microsoft's Windows PowerShell 5.1 docs into files powershell_help can read.

    python build_manual.py <reference/5.1 folder> <its expected sha256> <5.1 platform profile> <output folder>

Writes one page per command or about_ topic, index.json (aliases and the parameters that
providers such as Cert: add) and types.jsonl (.NET members from PSScriptAnalyzer's profile
of a real Windows PowerShell 5.1). The checksum covers the pages, not the download, because
GitHub does not promise that a source archive keeps the same bytes.
"""
import hashlib
import json
import re
import sys
from pathlib import Path


def checksum(folder):
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*.md"), key=lambda p: p.relative_to(folder).as_posix()):
        digest.update(path.relative_to(folder).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def split_page(text):
    """(title, aliases, body) with the front matter removed and links reduced to their text."""
    front, body = "", text
    if text.startswith("---"):
        _, front, body = text.split("---", 2)
    title = re.search(r"^title:\s*(.+?)\s*$", front, re.M)
    listed = re.search(r"^aliases:\s*\n((?:\s+- .+\n?)+)", front, re.M)
    aliases = re.findall(r"- (\S+)", listed.group(1)) if listed else []
    body = re.sub(r"(?<!!)\[([^\]\n]+(?:\n[^\]\n]+)?)\]\([^)\s]+\)", r"\1", body)
    return title.group(1).strip("'\"") if title else "", aliases, body.strip() + "\n"


def provider_parameters(body):
    """{parameter: provider} for parameters that exist only in a provider's drive."""
    found = {}
    for name, text in re.findall(r"^### -(\w+)\n(.*?)(?=^#{2,3} |\Z)", body, re.M | re.S):
        match = re.search(r"(?:dynamic parameter made available by|parameter is only available in) the \**(\w+)\**"
                          r"(?: and \**\w+\**)? providers?", " ".join(text.replace("\n> ", "\n").split()))
        if match:
            found[name] = match.group(1)
    return found


def type_members(types):
    """Yield (full name, members) for every type, nested types as Outer+Inner."""
    def walk(name, data):
        data = data or {}
        static, instance = data.get("Static") or {}, data.get("Instance") or {}

        def methods(side):
            return {m: {"returns": v.get("ReturnType"), "overloads": v.get("OverloadParameters") or [[]]}
                    for m, v in (side.get("Methods") or {}).items()}

        def values(side):
            return {m: (v or {}).get("Type") for kind in ("Properties", "Fields") for m, v in (side.get(kind) or {}).items()}
        yield name, {"enum": bool(data.get("IsEnum")), "constructors": instance.get("Constructors") or [],
                     "methods": methods(instance), "properties": values(instance),
                     "static_methods": methods(static), "static_properties": values(static)}
        for side in (static, instance):
            for inner, inner_data in (side.get("NestedTypes") or {}).items():
                yield from walk(f"{name}+{inner}", inner_data)
    for assembly in types["Assemblies"].values():
        for namespace, members in (assembly.get("Types") or {}).items():
            for name, data in members.items():
                yield from walk(f"{namespace}.{name}", data)


def build(docs, profile, target):
    target.mkdir(parents=True)
    index = {"titles": {}, "aliases": {}, "provider_parameters": {}, "accelerators": {}}
    for path in sorted(docs.rglob("*.md")):
        title, aliases, body = split_page(path.read_text(encoding="utf-8-sig"))
        key = path.stem.lower()
        if key == "index":
            continue
        (target / f"{key}.md").write_text(body)
        index["titles"][key] = path.stem if path.stem.startswith("about_") else title or path.stem
        index["aliases"].update({a.lower(): key for a in aliases})
        if found := provider_parameters(body):
            index["provider_parameters"][key] = {p.lower(): provider for p, provider in found.items()}
    types = json.loads(profile.read_text(encoding="utf-8-sig"))["Runtime"]["Types"]
    index["accelerators"] = {k.lower(): v["Type"] for k, v in types["TypeAccelerators"].items()}
    with open(target / "types.jsonl", "w") as out:
        # A few types appear in more than one assembly; dict() keeps one of each.
        for name, members in sorted(dict(type_members(types)).items(), key=lambda item: item[0]):
            out.write(f"{name}\t{json.dumps(members, separators=(',', ':'))}\n")
    (target / "index.json").write_text(json.dumps(index))
    return index


if __name__ == "__main__":
    docs, expected, profile, target = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    actual = checksum(docs)
    if actual != expected:
        sys.exit(f"the PowerShell docs do not match their checksum: expected {expected}, got {actual}")
    index = build(docs, profile, target)
    added = index["provider_parameters"]
    if not ("deletekey" in added.get("remove-item", {}) and "expiringindays" in added.get("get-childitem", {})):
        sys.exit("the docs no longer describe provider parameters in the expected form")
    print(len(index["titles"]), "pages,", sum(map(len, index["provider_parameters"].values())), "provider parameters")
