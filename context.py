"""Pick relevant project files and redact likely credentials before sending them to an AI provider."""
import os
import re
from pathlib import Path

import safe_files

TYPES = {".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".py", ".md", ".sql"}
MAX_SCAN_FILES = 2000
MAX_SCAN_BYTES = 20_000_000

# Match common secret-bearing assignments in environment files, source code,
# and JSON/YAML-like configuration. The value may be quoted or unquoted.
SECRET_ASSIGNMENT = re.compile(
    r"""(?im)(?P<prefix>(?:^|[,{]\s*|(?:[A-Za-z_$][\w$]*\s*\.\s*)+)(?:export\s+)?(?:(?:const|let|var)\s+)?["']?[A-Za-z0-9_.-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|auth(?:entication)?[_-]?token|client[_-]?secret|service[_-]?role|database[_-]?url|connection[_-]?string|secret|password|passwd|credential|private[_-]?key|authorization|bearer)[A-Za-z0-9_.-]*["']?\s*[:=]\s*)(?P<value>"[^"\r\n]*"|'[^'\r\n]*'|[^,;\s}#\r\n]+)"""
)
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")
PRIVATE_KEY_BLOCK = re.compile(
    r"(?s)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
KNOWN_KEYS = re.compile(
    r"AIza[\w-]{20,}|sk-[\w-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}"
)


def redact(text):
    """Remove common credential formats while preserving surrounding source."""
    text = PRIVATE_KEY_BLOCK.sub("[REDACTED PRIVATE KEY BLOCK]", text)
    # Redact bearer credentials before the generic Authorization assignment
    # matcher, which may otherwise consume only the word "Bearer".
    text = BEARER.sub("Bearer [REDACTED]", text)
    text = SECRET_ASSIGNMENT.sub(
        lambda match: match.group("prefix") + "[REDACTED]",
        text,
    )
    return KNOWN_KEYS.sub("[REDACTED TOKEN]", text)


def build(root, task=""):
    root = Path(root)
    found = {}
    scanned_files = 0
    scanned_bytes = 0
    skip = safe_files.BLOCKED_DIRS | {".wrangler", ".vercel"}
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(
            d for d in dirs
            if d.lower() not in skip and not d.startswith("_stitch")
            and not (Path(folder) / d).is_symlink()
        )
        for name in sorted(names):
            path = Path(folder, name)
            if path.suffix.lower() not in TYPES:
                continue
            if scanned_files >= MAX_SCAN_FILES or scanned_bytes >= MAX_SCAN_BYTES:
                break
            rel = path.relative_to(root).as_posix()
            try:
                safe_files.check_path(root, rel)
                size = path.stat().st_size
                if size > 100_000 or scanned_bytes + size > MAX_SCAN_BYTES:
                    continue
                content = path.read_text("utf-8-sig")
                found[rel] = redact(content)
                scanned_files += 1
                scanned_bytes += size
            except (OSError, ValueError, UnicodeError):
                continue
        if scanned_files >= MAX_SCAN_FILES or scanned_bytes >= MAX_SCAN_BYTES:
            break

    lower = task.lower()
    words = set(re.findall(r"[a-z0-9]{4,}", lower))

    def score(rel):
        name = rel.rsplit("/", 1)[-1].lower()
        named = 1000 if rel.lower() in lower else 500 if name in lower else 0
        in_path = sum(20 for word in words if word in rel.lower())
        in_text = sum(1 for word in words if word in found[rel].lower())
        main = 5 if name in ("index.html", "readme.md") else 0
        return named + in_path + in_text + main

    chosen, used = [], 0
    for rel in sorted(found, key=lambda item: (-score(item), item.count("/"), item)):
        size = len(found[rel])
        if len(chosen) < 20 and used + size <= 150_000:
            chosen.append(rel)
            used += size

    context = "ALL PROJECT FILES:\n" + "\n".join(sorted(found)[:400])
    context += "".join(f"\n\nFILE: {rel}\n{found[rel]}" for rel in chosen)
    return {
        "context": context if found else "",
        "files": chosen,
        "characters": used,
    }
