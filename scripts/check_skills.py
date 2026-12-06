#!/usr/bin/env python3
"""Check skill metadata, in-plugin paths and manifests of this repository.

Standard library only. This is a repository check, not a full YAML or Agent Skills
validator: loading the plugin in a real client is still checked separately (AGENTS.md).
"""

import json
from pathlib import Path
import re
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
    check_manifests()

    for warning in warnings:
        print(f"warning: {warning}")
    if errors:
        for error in errors:
            print(f"error: {error}")
        sys.exit(f"FAILED: {len(errors)} errors")
    print(f"OK: {len(names)} skills, descriptions {total} chars in total, in-plugin paths resolve.")


if __name__ == "__main__":
    main()
