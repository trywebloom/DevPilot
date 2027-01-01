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

IGNORED = safe_files.BLOCKED_DIRS | {
    ".git", ".next", ".nuxt", ".vercel", ".wrangler", "coverage",
    "dist", "build", ".idea", ".vscode", "__pycache__",
}
SOURCE = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
MAX_FILES = 1500
MAX_FILE_BYTES = 300_000
IMPORT_RE = re.compile(
    r"""(?:from\s*|import\s*)["']([^"']+)["']|require\(\s*["']([^"']+)["']\s*\)"""
)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}


def analyze(root: Path) -> dict:
    root = root.resolve()
    files, findings, extensions = [], [], {}
    hashes: dict[str, list[str]] = {}
    package = _read_json(root / "package.json")
    pyproject = root / "pyproject.toml"
    requirements = root / "requirements.txt"
    dependencies = sorted(set(
        list((package.get("dependencies") or {}).keys())
        + list((package.get("devDependencies") or {}).keys())
    )) if isinstance(package, dict) else []

    frameworks = []
    for name, markers in {
        "React": ("react",),
        "Next.js": ("next",),
        "Vue": ("vue",),
        "Nuxt": ("nuxt",),
        "Vite": ("vite",),
        "Express": ("express",),
        "FastAPI": ("fastapi",),
        "Django": ("django",),
        "Flask": ("flask",),
    }.items():
        if any(m in dependencies for m in markers):
            frameworks.append(name)
    if (root / "manage.py").exists() and "Django" not in frameworks:
        frameworks.append("Django")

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

    if not dependencies and not requirements.exists() and not pyproject.exists() and not package:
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
            "A clean report does not prove the project is free of defects.",
        ],
    }
