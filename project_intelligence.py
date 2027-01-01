"""Read-only project inventory and lightweight static health analysis.

This module never imports or executes project code. Findings are heuristics and
must be reviewed before treating them as confirmed defects.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
from pathlib import Path

import safe_files

try:
    import tomllib
except ImportError:  # Python versions before 3.11
    tomllib = None

IGNORED = safe_files.BLOCKED_DIRS | {
    ".git", ".next", ".nuxt", ".vercel", ".wrangler", "coverage",
    "dist", "build", ".idea", ".vscode", "__pycache__",
}
SOURCE = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
MAX_FILES = 1500
MAX_FILE_BYTES = 300_000


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}


def _normalise_package(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _requirements_dependencies(path: Path) -> set[str]:
    """Read simple PEP 508 requirement names without installing or importing them."""
    found = set()
    try:
        lines = path.read_text("utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return found
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(("#", "-", "git+", "http:", "https:")):
            continue
        match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if match:
            found.add(_normalise_package(match.group(1)))
    return found


def _pyproject_dependencies(path: Path) -> set[str]:
    if tomllib is None:
        return set()
    try:
        data = tomllib.loads(path.read_text("utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return set()
    project = data.get("project", {}) if isinstance(data, dict) else {}
    entries = list(project.get("dependencies", []) or [])
    optional = project.get("optional-dependencies", {}) or {}
    if isinstance(optional, dict):
        for group in optional.values():
            if isinstance(group, list):
                entries.extend(group)
    found = set()
    for entry in entries:
        if isinstance(entry, str):
            match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", entry.strip())
            if match:
                found.add(_normalise_package(match.group(1)))
    return found


def analyze(root: Path) -> dict:
    root = root.resolve()
    files, findings, extensions = [], [], {}
    hashes: dict[str, list[str]] = {}
    package = _read_json(root / "package.json")
    pyproject = root / "pyproject.toml"
    requirements = root / "requirements.txt"

    js_dependencies = set()
    if isinstance(package, dict):
        for section in ("dependencies", "devDependencies", "optionalDependencies"):
            values = package.get(section) or {}
            if isinstance(values, dict):
                js_dependencies.update(_normalise_package(k) for k in values)

    python_dependencies = _requirements_dependencies(requirements)
    python_dependencies.update(_pyproject_dependencies(pyproject))
    dependencies = sorted(js_dependencies | python_dependencies)

    frameworks = []
    framework_markers = {
        "React": "react",
        "Next.js": "next",
        "Vue": "vue",
        "Nuxt": "nuxt",
        "Vite": "vite",
        "Express": "express",
        "FastAPI": "fastapi",
        "Django": "django",
        "Flask": "flask",
    }
    for label, marker in framework_markers.items():
        if marker in dependencies:
            frameworks.append(label)
    if (root / "manage.py").exists() and "Django" not in frameworks:
        frameworks.append("Django")

    manifest_found = bool(
        package or requirements.exists() or pyproject.exists()
    )
    for current, dirs, names in os.walk(root, followlinks=False):
        base = Path(current)
        dirs[:] = [
            d for d in dirs
            if d not in IGNORED and not d.startswith(".")
            and not (base / d).is_symlink()
        ]
        for name in names:
            path = base / name
            if path.is_symlink() or path.suffix.lower() not in SOURCE:
                continue
            rel = path.relative_to(root).as_posix()
            try:
                safe_files.check_path(root, rel)
                size = path.stat().st_size
                if size > MAX_FILE_BYTES:
                    continue
                data = path.read_bytes()
            except (OSError, ValueError):
                continue
            files.append(rel)
            ext = path.suffix.lower()
            extensions[ext] = extensions.get(ext, 0) + 1
            hashes.setdefault(hashlib.sha256(data).hexdigest(), []).append(rel)
            if ext == ".py":
                try:
                    ast.parse(data.decode("utf-8-sig"), filename=rel)
                except (SyntaxError, UnicodeError) as exc:
                    findings.append({
                        "severity": "high",
                        "type": "python_syntax_error",
                        "file": rel,
                        "line": getattr(exc, "lineno", None),
                        "message": getattr(exc, "msg", "Unable to parse Python source."),
                    })
            if len(files) >= MAX_FILES:
                break
        if len(files) >= MAX_FILES:
            break

    for group in hashes.values():
        if len(group) > 1:
            findings.append({
                "severity": "low", "type": "duplicate_file_content",
                "files": sorted(group),
                "message": "Files have identical content; review whether duplication is intentional.",
            })

    if not manifest_found:
        findings.append({
            "severity": "medium", "type": "missing_dependency_manifest",
            "message": "No common package/dependency manifest was detected.",
        })

    counts = {level: sum(1 for f in findings if f["severity"] == level)
              for level in ("high", "medium", "low")}
    score = max(0, 100 - counts["high"] * 15 - counts["medium"] * 7 - counts["low"] * 2)
    return {
        "status": "analysis_complete",
        "project_root": str(root),
        "files_scanned": len(files),
        "limit_reached": len(files) >= MAX_FILES,
        "frameworks": frameworks,
        "dependency_count": len(dependencies),
        "dependencies": dependencies[:200],
        "extension_summary": extensions,
        "health_score": score,
        "finding_counts": counts,
        "findings": findings,
        "limitations": [
            "Read-only heuristic analysis; project code is never executed.",
            "Import resolution, unused-code detection and bug severity are not yet comprehensive.",
            "Framework and dependency detection is based on package manifests, not a complete import graph.",
            "A clean report does not prove the project is free of defects.",
        ],
    }
