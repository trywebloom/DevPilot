"""Pick the project files most relevant to a task."""
import os, re
from pathlib import Path
import safe_files

TYPES = {".html", ".css", ".js", ".jsx", ".ts", ".tsx", ".py", ".md", ".sql"}
HIDE = re.compile(r"(?i)(api[_-]?key|secret|password|access[_-]?token|private[_-]?key)[\"']?\s*[:=]\s*[\"'][^\"']+[\"']")
KEYS = re.compile(r"AIza[\w-]{20,}|sk-[\w-]{20,}")

def build(root, task=""):
    found = {}
    skip = safe_files.BLOCKED_DIRS | {".wrangler", ".vercel"}
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in skip and not d.startswith("_stitch")]
        for name in names:
            path = Path(folder, name)
            rel = path.relative_to(root).as_posix()
            if path.suffix.lower() not in TYPES:
                continue
            try:
                safe_files.check_path(root, rel)
                if path.stat().st_size <= 100_000:
                    text = path.read_text("utf-8-sig")
                    found[rel] = KEYS.sub("[hidden]", HIDE.sub("[hidden]", text))
            except (OSError, ValueError):
                continue
    lower = task.lower()
    words = set(re.findall(r"[a-z0-9]{4,}", lower))

    def score(rel):
        name = rel.rsplit("/", 1)[-1].lower()
        named = 1000 if rel.lower() in lower else 500 if name in lower else 0
        in_path = sum(20 for w in words if w in rel.lower())
        in_text = sum(1 for w in words if w in found[rel].lower())
        main = 5 if name in ("index.html", "readme.md") else 0
        return named + in_path + in_text + main

    chosen, used = [], 0
    for rel in sorted(found, key=lambda r: (-score(r), r.count("/"), r)):
        if len(chosen) < 20 and used + len(found[rel]) <= 150_000:
            chosen.append(rel)
            used += len(found[rel])
    context = "ALL PROJECT FILES:\n" + "\n".join(sorted(found)[:400])
    context += "".join(f"\n\nFILE: {r}\n{found[r]}" for r in chosen)
    return {"context": context if found else "", "files": chosen, "characters": used}
