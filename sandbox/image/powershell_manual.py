"""Look up Windows PowerShell 5.1 commands and .NET types inside the python_run sandbox.

    from powershell_manual import powershell_help
    powershell_help("Remove-Item")                  # parameters and examples
    powershell_help("Remove-Item", "DeleteKey")     # one parameter, or text to find in the page
    powershell_help("about_Certificate_Provider", "expired")
    powershell_help("X509Certificate2")             # a .NET type's real methods and properties
    powershell_help("X509Certificate2", "Delete")   # does it have this member?

Each call prints a report that starts with FOUND or NOT FOUND and returns True when found.
It covers the modules that ship in Windows PowerShell itself. ActiveDirectory, PKI,
Microsoft Graph, Intune and other separate modules are not included, so NOT FOUND does not
prove that such a command does not exist.

The pages are Microsoft's PowerShell-Docs (CC BY 4.0), shortened; build_manual.py makes them.
"""
import difflib
import functools
import json
import re
from pathlib import Path

MANUAL = Path("/opt/powershell/manual")
REPORT_CHARS = 5000
COMMON = {"verbose", "debug", "erroraction", "warningaction", "informationaction", "errorvariable", "warningvariable",
          "informationvariable", "outvariable", "outbuffer", "pipelinevariable"}
NOT_COVERED = ("Not in the Windows PowerShell 5.1 manual. Commands from separate modules (ActiveDirectory, PKI, "
               "Microsoft.Graph, Intune) and types from other assemblies are not covered: tell the user it is unconfirmed.")


@functools.cache
def _index():
    return json.loads((MANUAL / "index.json").read_text())


def provider_parameter(command, parameter):
    """The provider (Certificate, Registry...) that adds this parameter in 5.1, or None."""
    try:
        index = _index()
    except OSError:
        return None
    key = command.lower()
    return index["provider_parameters"].get(index["aliases"].get(key, key), {}).get(parameter.lower())


def _print(found, title, body):
    if len(body) > REPORT_CHARS:
        body = body[:REPORT_CHARS].rsplit("\n", 1)[0] + "\n[... more: pass a second argument to see one part]"
    print(f"HELP {title}: {'FOUND' if found else 'NOT FOUND'}\n{body.strip()}\n")
    return found


def _sections(body, level):
    """[(heading, text)] split at headings of this level or higher, ignoring # lines in code."""
    out, heading, lines, code = [], "", [], False
    for line in body.splitlines():
        if line.startswith("```"):
            code = not code
        match = None if code else re.match(rf"^#{{1,{level}}} (.+)$", line)
        if match:
            out.append((heading, "\n".join(lines).strip()))
            heading, lines = match.group(1).strip(), []
        else:
            lines.append(line)
    out.append((heading, "\n".join(lines).strip()))
    return [(h, t) for h, t in out if h or t]


def _parameters(body):
    """{name: (type, first sentence)} from a command's PARAMETERS section."""
    out = {}
    for heading, text in _sections(body, 3):
        if re.fullmatch(r"-\w+", heading):
            kind = re.search(r"^Type: (\S+)", text, re.M)
            prose = " ".join(re.sub(r"```.*?```", "", text, flags=re.S).replace("> [!NOTE]", "").replace("\n> ", "\n").split())
            out[heading[1:]] = (kind.group(1).rsplit(".", 1)[-1] if kind else "", re.split(r"(?<=[.!]) ", prose)[0][:160])
    return out


def _command(title, key, body, detail):
    parts = dict(_sections(body, 2))
    parameters = _parameters(body)
    added = _index()["provider_parameters"].get(key, {})
    if detail:
        wanted = detail.lstrip("-").lower()
        for heading, text in _sections(body, 3):
            if heading.lower() == "-" + wanted:
                return _print(True, f"{title} {heading}", text)
        if wanted in COMMON and "<CommonParameters>" in body:
            return _print(True, f"{title} -{wanted}", "A common parameter: every cmdlet accepts it.")
        if detail.startswith("-"):
            close = difflib.get_close_matches(wanted, [p.lower() for p in parameters], 3)
            return _print(False, f"{title} {detail}", f"{title} has no parameter {detail} in Windows PowerShell 5.1."
                          + (f" Similar: {', '.join('-' + p for p in parameters if p.lower() in close)}." if close else "")
                          + f" All: {', '.join('-' + p for p in parameters)}.")
        return _find(title, body, detail)
    lines = [parts.get("SYNOPSIS", ""), "", "PARAMETERS"]
    for name, (kind, text) in parameters.items():
        only = f" [only in the {added[name.lower()]} provider's drive]" if name.lower() in added else ""
        lines.append(f"-{name} <{kind}>{only} {'' if only else text}".rstrip())
    examples = [f"# {h.split(':', 1)[-1].strip()}\n" + "\n".join(re.findall(r"```powershell\n(.*?)```", t, re.S)).strip()
                for h, t in _sections(body, 3) if h.startswith("Example")]
    if examples:
        lines += ["", "EXAMPLES"]
        for example in examples:
            if len("\n".join(lines)) + len(example) > REPORT_CHARS - 200:
                break
            lines.append(example)
    return _print(True, title, "\n".join(lines))


def _find(title, body, detail):
    wanted = detail.lower()
    sections = _sections(body, 3)
    hits = [s for s in sections if wanted in s[0].lower()] or [s for s in sections if wanted in s[1].lower()]
    if not hits:
        return _print(False, f"{title} {detail!r}", f"The page does not mention {detail!r}. Sections: "
                      + "; ".join(h for h, _ in sections if h))
    return _print(True, f"{title} {detail!r}", "\n\n".join(f"## {h}\n{t}" for h, t in hits))


def _short(name):
    """System.Collections.Generic.List`1 -> List; keeps [] and drops namespaces."""
    return re.sub(r"`\d+", "", re.sub(r"[\w.]+\.(?=\w)", "", name)) if isinstance(name, str) else "object"


def _find_types(name):
    """Matching (full name, members), from an exact full name, an accelerator or a short name."""
    wanted = re.sub(r"\[.*$", "", name.strip().strip("[]")).lower()
    wanted = _index()["accelerators"].get(wanted, wanted).lower()
    exact, short = [], []
    with open(MANUAL / "types.jsonl") as lines:
        for line in lines:
            full, _, data = line.partition("\t")
            bare = re.sub(r"`\d+", "", full).lower()
            if bare == wanted or full.lower() == wanted or bare == "system." + wanted:
                exact.append((full, data))
            elif "." not in wanted and re.split(r"[.+]", bare)[-1] == wanted:
                short.append((full, data))
    # Several types can share a short name: .NET's own first, then the fewest type arguments.
    matches = sorted(exact or short, key=lambda m: (not m[0].startswith("System."), m[0].count("."), m[0]))
    return [(full, json.loads(data)) for full, data in matches]


def _type(full, members, detail):
    lines, names = [], []

    def method(name, data, static):
        for overload in data["overloads"]:
            yield f"{'static ' if static else ''}{name}({', '.join(map(_short, overload))}) -> {_short(data['returns'])}"
    entries = [("new", f"new({', '.join(map(_short, c))})") for c in members["constructors"]]
    for static in (False, True):
        prefix = "static_" if static else ""
        for name, kind in members[prefix + "properties"].items():
            value = members["enum"] and static
            if not (members["enum"] and not static):  # an enum's own value__ field is noise
                entries.append((name, name if value else f"{'static ' if static else ''}{name} <{_short(kind)}>"))
        for name, data in members[prefix + "methods"].items():
            if name not in ("Equals", "GetHashCode", "GetType", "ToString", "ReferenceEquals") and not members["enum"]:
                entries += [(name, line) for line in method(name, data, static)]
    names = list(dict.fromkeys(n for n, _ in entries))
    if detail:
        wanted = detail.strip(".()").lower()
        if wanted in ("equals", "gethashcode", "gettype", "tostring"):
            return _print(True, f"[{full}] {detail}", "Every .NET object has this method.")
        lines = [line for n, line in entries if n.lower() == wanted]
        if lines:
            return _print(True, f"[{full}] {detail}", "\n".join(lines))
        close = difflib.get_close_matches(wanted, [n.lower() for n in names], 3)
        return _print(False, f"[{full}] {detail}", f"{full} has no method or property named {detail} in Windows PowerShell 5.1."
                      + (f" Similar: {', '.join(n for n in names if n.lower() in close)}." if close else "")
                      + f" All: {', '.join(names)}. (PowerShell itself adds some properties, such as PSPath and Count.)")
    return _print(True, f"[{full}]", ("Enum values:\n" if members["enum"] else "") + "\n".join(line for _, line in entries))


def powershell_help(name, detail=None):
    """Print the manual entry for a command, about_ topic or .NET type (see the module docstring)."""
    name = str(name).strip()
    detail = str(detail).strip() if detail else None
    index = _index()
    key = name.lower()
    key = index["aliases"].get(key, key)
    if key in index["titles"]:
        title, body = index["titles"][key], (MANUAL / f"{key}.md").read_text()
        if "## SYNTAX" in body:
            return _command(title, key, body, detail)
        if detail:
            return _find(title, body, detail)
        sections = _sections(body, 3)
        return _print(True, title, "Sections: " + "; ".join(h for h, _ in sections) + "\n\n" + body)
    if types := _find_types(name):
        found = _type(*types[0], detail)
        if len(types) > 1:
            print(f"NOTE: other types with this name: {', '.join(full for full, _ in types[1:6])}. Use the full name for those.\n")
        return found
    known = list(index["titles"].values())
    close = [k for k in difflib.get_close_matches(key, [t.lower() for t in known], 4)]
    return _print(False, name, NOT_COVERED + (f" Similar: {', '.join(t for t in known if t.lower() in close)}." if close else ""))
