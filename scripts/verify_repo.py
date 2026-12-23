#!/usr/bin/env python3
"""Repository hygiene verifier (stdlib-only, Python 3.11+).

Checks:
1. No secret files (.env, .env.local, *.pem, *.key) are tracked by Git.
2. Relative Markdown links resolve to existing files in the repository.
3. JSON files parse cleanly and YAML files contain no tabs (+ PyYAML if installed).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_SUFFIXES = (".pem", ".key")
FORBIDDEN_NAMES = {".env", ".env.local"}

MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def git_files(include_untracked: bool = False) -> list[Path]:
    cmd = ["git", "ls-files"]
    if include_untracked:
        cmd.extend(["--cached", "--others", "--exclude-standard"])
    res = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, check=True)
    files: list[Path] = []
    for line in res.stdout.splitlines():
        if not line:
            continue
        p = ROOT / line
        if p.is_file():
            files.append(p)
    return files


def check_tracked_secrets() -> list[str]:
    errors: list[str] = []
    for path in git_files(include_untracked=False):
        name = path.name
        if name in FORBIDDEN_NAMES or name.endswith(FORBIDDEN_SUFFIXES):
            rel = path.relative_to(ROOT)
            errors.append(f"[SECRET] Forbidden file tracked by Git: {rel}")
    return errors


def check_markdown_links(files: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in files:
        if path.suffix.lower() != ".md":
            continue
        rel = path.relative_to(ROOT)
        raw = path.read_text(encoding="utf-8")
        scrubbed = FENCE_RE.sub("", raw)
        scrubbed = INLINE_CODE_RE.sub("", scrubbed)
        for match in MD_LINK_RE.finditer(scrubbed):
            target = match.group(1).strip()
            if not target or target.startswith(("#", "http://", "https://", "mailto:")):
                continue
            target_path = target.split("#", 1)[0].split("?", 1)[0]
            if not target_path:
                continue
            resolved = (path.parent / target_path).resolve()
            if not resolved.exists():
                errors.append(f"[LINK] Broken link '{target}' in {rel}")
    return errors


def check_json_and_yaml(files: list[Path]) -> list[str]:
    errors: list[str] = []
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        yaml = None

    for path in files:
        rel = path.relative_to(ROOT)
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errors.append(f"[JSON] Invalid JSON in {rel}: {exc}")
        elif suffix in {".yml", ".yaml"}:
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), start=1):
                if "\t" in line:
                    errors.append(f"[YAML] Tab character found in {rel}:{lineno}")
            if yaml is not None:
                try:
                    yaml.safe_load(text)
                except yaml.YAMLError as exc:
                    errors.append(f"[YAML] Invalid YAML in {rel}: {exc}")
    return errors


def main() -> int:
    files = git_files(include_untracked=True)
    errors: list[str] = []
    errors.extend(check_tracked_secrets())
    errors.extend(check_markdown_links(files))
    errors.extend(check_json_and_yaml(files))

    if errors:
        print("Repository verification FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"Repository verification PASSED ({len(files)} file(s) checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
