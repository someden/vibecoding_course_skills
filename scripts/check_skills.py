#!/usr/bin/env python3
"""Check skill metadata, in-plugin paths, step references and manifests of this repository.

Standard library only. With --claude it also runs Claude Code's own checks (needs the
`claude` CLI): `plugin validate --strict --profile directory` and the token cost from
`plugin details`. Loading the plugin in a real client is still checked separately (AGENTS.md).
"""

import json
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# argument-hint is the Claude Code slash-menu hint; Codex loads skills with it and only
# its sample quick_validate.py complains (AGENTS.md, «Проверка перед коммитом»).
SKILL_FIELDS = {"name", "description", "argument-hint"}
ROLE_FIELDS = {"name", "description", "tools", "model"}
# A concrete in-plugin path: ../…/file.md or references/file.md. Templates with <…> do not match.
PATH = re.compile(r"(?<![\w./-])((?:\.\./)+[\w./-]+\.md|references/[\w.-]+\.md)")
FENCE = re.compile(r"```.*?```", re.S)
BODY_LIMIT = 12_000
# «шаг 4», «шаге 3», «шаги 6–7» inside a skill point at its own numbered steps.
STEP_REF = re.compile(r"(?<![\w-])шаг(?:е|а|у|ом|и|ах|ам)?\s+(\d+)(?:\s*[–-]\s*(\d+))?", re.I)
STEP_HEAD = re.compile(r"^#{2,4}\s+(\d+)(?:\s*[–-]\s*(\d+))?\.", re.M)
STEP_ITEM = re.compile(r"^- \[ \] (\d+)\.", re.M)
# Token cost from `claude plugin details`: always-on is paid in every session of every project
# with the plugin, on-invoke per skill call. Raise a limit only on purpose (AGENTS.md).
ALWAYS_ON_LIMIT = 5_500
ON_INVOKE_LIMIT = 5_500
# Findings of `claude plugin validate --strict --profile directory` that are known and accepted.
KNOWN_FINDINGS = {
    "ICON_MISSING": "no plugin icon; optional",
    "LICENSE_MISSING": "no LICENSE; the license is the repository author's decision",
}

errors = []
warnings = []


def frontmatter(path, allowed):
    text = path.read_text(encoding="utf-8")
    parts = text.split("---\n", 2)
    if len(parts) != 3 or parts[0]:
        errors.append(f"{path.relative_to(ROOT)}: no frontmatter")
        return {}, ""
    fields = {}
    for line in parts[1].splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([a-z][a-z-]*):\s*(.+)", line)
        if not match:
            errors.append(f"{path.relative_to(ROOT)}: frontmatter line is not a flat scalar: {line[:60]}")
            continue
        key, value = match.groups()
        if value.startswith('"'):
            value = json.loads(value)
        fields[key] = value
    extra = set(fields) - allowed
    if extra:
        errors.append(f"{path.relative_to(ROOT)}: unexpected frontmatter fields {sorted(extra)}")
    return fields, parts[2]


def check_paths(path):
    prose = FENCE.sub("", path.read_text(encoding="utf-8"))
    for link in sorted(set(PATH.findall(prose))):
        target = (path.parent / link).resolve()
        if not target.is_relative_to(ROOT):
            errors.append(f"{path.relative_to(ROOT)}: path leaves the plugin: {link}")
        elif not target.is_file():
            errors.append(f"{path.relative_to(ROOT)}: missing file {link}")


def numbers(matches):
    found = set()
    for first, last in matches:
        found |= set(range(int(first), int(last or first) + 1))
    return found


def check_steps(skill):
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    heads = numbers(STEP_HEAD.findall(text))
    items = {int(n) for n in STEP_ITEM.findall(text)}
    if heads and items and heads != items:
        errors.append(f"{skill.relative_to(ROOT)}/SKILL.md: checklist steps {sorted(items)} "
                      f"differ from step headings {sorted(heads)}")
    steps = heads | items
    if not steps:
        return
    for path in [skill / "SKILL.md", *sorted((skill / "references").glob("*.md"))]:
        prose = FENCE.sub("", path.read_text(encoding="utf-8"))
        for match in STEP_REF.finditer(prose):
            missing = sorted(numbers([match.groups()]) - steps)
            if missing:
                line = prose[:match.start()].count("\n") + 1
                errors.append(f"{path.relative_to(ROOT)}:{line}: «{match.group(0)}» points at "
                              f"missing step {missing}")


def check_skill(entry):
    rel = entry.relative_to(ROOT)
    fields, body = frontmatter(entry, SKILL_FIELDS)
    name = fields.get("name", "")
    if not (len(name) <= 64 and NAME.fullmatch(name)) or name != entry.parent.name:
        errors.append(f"{rel}: name {name!r} must match the folder name")
    description = fields.get("description", "")
    if not 1 <= len(description) <= 1024:
        errors.append(f"{rel}: description length {len(description)}, limit 1024")
    if "../" in description:
        errors.append(f"{rel}: relative path in description")
    if "<" in description or ">" in description:
        errors.append(f"{rel}: angle brackets in description (Codex validator rejects them)")
    if len(body) > BODY_LIMIT:
        warnings.append(f"{rel}: body {len(body)} chars, guideline ~{BODY_LIMIT}")
    ui = entry.parent / "agents/openai.yaml"
    if not ui.is_file():
        errors.append(f"{rel}: no agents/openai.yaml")
    else:
        text = ui.read_text(encoding="utf-8")
        for key in ("display_name", "short_description"):
            if f"{key}:" not in text:
                errors.append(f"{ui.relative_to(ROOT)}: no {key}")
    return name, len(description)


def check_manifests():
    claude = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    codex = json.loads((ROOT / ".codex-plugin/plugin.json").read_text())
    if claude["name"] != codex["name"]:
        errors.append("plugin names differ in .claude-plugin and .codex-plugin")
    if claude["version"] != codex["version"]:
        errors.append(f"plugin versions differ: Claude {claude['version']}, Codex {codex['version']}")
    for manifest in (".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json"):
        data = json.loads((ROOT / manifest).read_text())
        for plugin in data["plugins"]:
            source = plugin["source"]
            source = source if isinstance(source, str) else source.get("path", "")
            if (ROOT / source).resolve() != ROOT:
                errors.append(f"{manifest}: source {source!r} is not the repository root")
    if (ROOT / codex["skills"]).resolve() != ROOT / "skills":
        errors.append(f".codex-plugin/plugin.json: skills {codex['skills']!r} is not ./skills/")


def claude(*args):
    result = subprocess.run(["claude", *args], cwd=ROOT, capture_output=True, text=True)
    return result.stdout


def tokens(value):
    value = value.replace(",", "")
    return round(float(value[:-1]) * 1000) if value.endswith("k") else int(value)


def check_claude():
    report = json.loads(claude("plugin", "validate", ".", "--strict", "--profile", "directory", "--json"))
    for content in report.get("contents", []):
        for kind in ("errors", "warnings"):
            for finding in content.get(kind, []):
                message = finding.get("message", "")
                if kind == "warnings" and message.startswith("CLAUDE.md at the plugin root"):
                    continue  # the repository's own rules file, not plugin context
                errors.append(f"plugin validate: {finding.get('path')}: {message}")
    for finding in report.get("directory", {}).get("findings", []):
        code, file = finding.get("code"), finding.get("file", "")
        if code in KNOWN_FINDINGS:
            warnings.append(f"plugin validate: {code} ({KNOWN_FINDINGS[code]})")
        elif code == "ARCHIVE_OS_METADATA_FILE" and not subprocess.run(
                ["git", "ls-files", "--error-unmatch", file], cwd=ROOT, capture_output=True).returncode == 0:
            continue  # on disk only and ignored by git, so it is not shipped
        else:
            errors.append(f"plugin validate: {code}: {file}: {finding.get('message')}")

    name = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())["name"]
    details = claude("--plugin-dir", str(ROOT), "plugin", "details", name)
    always = re.search(r"Always-on:\s+~([\d,.]+k?) tok", details)
    if not always:
        errors.append("plugin details: no «Always-on» line in the output")
        return
    if tokens(always.group(1)) > ALWAYS_ON_LIMIT:
        errors.append(f"plugin details: always-on ~{always.group(1)} tokens, limit {ALWAYS_ON_LIMIT}")
    worst = ("", 0)
    for component, _, on_invoke in re.findall(r"^\s{2}(\S+)\s+~([\d,.]+k?)\s+~([\d,.]+k?)\s*$",
                                              details, re.M):
        cost = tokens(on_invoke)
        worst = max(worst, (component, cost), key=lambda item: item[1])
        if cost > ON_INVOKE_LIMIT:
            errors.append(f"plugin details: {component} ~{on_invoke} tokens on invoke, limit {ON_INVOKE_LIMIT}")
    print(f"tokens: always-on ~{always.group(1)} (limit {ALWAYS_ON_LIMIT}), "
          f"largest on invoke {worst[0]} ~{worst[1]} (limit {ON_INVOKE_LIMIT})")


def main():
    entries = sorted((ROOT / "skills").glob("*/SKILL.md"))
    names, total = [], 0
    for entry in entries:
        name, length = check_skill(entry)
        names.append(name)
        total += length
    for role in sorted((ROOT / "agents").glob("*.md")):
        fields, _ = frontmatter(role, ROLE_FIELDS)
        if fields.get("name") != role.stem:
            errors.append(f"{role.relative_to(ROOT)}: name must match the file name")
    for path in sorted((ROOT / "skills").rglob("*.md")) + sorted((ROOT / "agents").glob("*.md")):
        check_paths(path)
    for entry in entries:
        check_steps(entry.parent)
    check_manifests()
    if "--claude" in sys.argv[1:]:
        check_claude()

    for warning in warnings:
        print(f"warning: {warning}")
    if errors:
        for error in errors:
            print(f"error: {error}")
        sys.exit(f"FAILED: {len(errors)} errors")
    print(f"OK: {len(names)} skills, descriptions {total} chars in total, in-plugin paths "
          f"and step references resolve.")


if __name__ == "__main__":
    main()
