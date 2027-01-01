"""Path checks, atomic writes, verified backups and rollback."""
import hashlib, json, os, re, shutil, tempfile, threading, uuid
from datetime import datetime
from pathlib import Path

BLOCKED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".next", ".ssh"}
SECRET = re.compile(r"^(\.env.*|\.npmrc|\.pypirc|manifest\.json\.devpilot|id_(rsa|ed25519).*|(credentials|secrets).*\.json|.*\.(pem|key|pfx|p12))$", re.I)
LOCK = threading.Lock()


def sha(data: bytes):
    return hashlib.sha256(data).hexdigest()


def check_path(root: Path, rel: str) -> Path:
    parts = rel.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") or ":" in p or p != p.rstrip(". ") for p in parts):
        raise ValueError("Unsafe path.")
    if any(p.lower() in BLOCKED_DIRS or SECRET.match(p) for p in parts):
        raise ValueError("Sensitive or ignored path is blocked.")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise ValueError("Links and junctions are not allowed.")
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("Path is outside the project.")
    return current


def atomic_write(target: Path, data: bytes):
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".devpilot-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if target.exists():
            shutil.copymode(target, tmp)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def replaced(data: bytes, old: str, new: str) -> bytes:
    """Replace exactly one match, keeping the file's BOM and line endings."""
    text = data.decode("utf-8")
    nl = "\r\n" if "\r\n" in text else "\n"
    old, new = (s.replace("\r\n", "\n").replace("\n", nl) for s in (old, new))
    if not old or text.count(old) != 1:
        raise ValueError("Old code must match exactly once in the current file.")
    return text.replace(old, new, 1).encode("utf-8")


def apply(root, backup_root, changes, hashes):
    """changes: [(path, old, new)], hashes: {path: sha256 seen at preview}."""
    with LOCK:
        plan = []
        for path, old, new in changes:
            target = check_path(root, path)
            before = target.read_bytes()
            if hashes.get(path) != sha(before):
                raise ValueError(f"{path} changed since the preview. Generate a new proposal.")
            plan.append((path, target, before, replaced(before, old, new)))
        backup_root = Path(backup_root)
        backup_root.mkdir(parents=True, exist_ok=True)
        backup_id = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:8]
        folder = backup_root / backup_id
        staging = Path(tempfile.mkdtemp(prefix=f".{backup_id}.tmp-", dir=backup_root))
        try:
            manifest = {"id": backup_id, "created": datetime.now().isoformat(), "files": {}}
            for path, _, before, after in plan:
                (staging / path).parent.mkdir(parents=True, exist_ok=True)
                (staging / path).write_bytes(before)
                manifest["files"][path] = {"before": sha(before), "after": sha(after)}
            (staging / "manifest.json.devpilot").write_text(json.dumps(manifest))
            # Publish only a complete backup. A crash or write failure while
            # staging cannot leave a partial backup that looks restorable.
            os.replace(staging, folder)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        attempted = []
        try:
            for path, target, before, after in plan:
                # Track before writing: atomic_write may replace the destination
                # and then raise while cleaning up its temporary file.
                attempted.append((path, target, before))
                atomic_write(target, after)
        except OSError as exc:
            failed = []
            for path, target, before in reversed(attempted):
                try:
                    atomic_write(target, before)
                except OSError:
                    failed.append(path)
            raise RuntimeError(
                f"Write failed. Backup {backup_id}. Not restored: {failed or 'none'}"
            ) from exc
        return backup_id, [p[0] for p in plan]


def rollback(root, backup_root, backup_id, force=False):
    if not re.fullmatch(r"\d{8}_\d{6}_[a-f0-9]{8}", backup_id):
        raise ValueError("Invalid backup ID.")
    with LOCK:
        backup_root = Path(backup_root).resolve()
        folder = backup_root / backup_id
        if (
            folder.is_symlink()
            or getattr(folder, "is_junction", lambda: False)()
            or not folder.is_dir()
            or not folder.resolve().is_relative_to(backup_root)
        ):
            raise FileNotFoundError("Backup not found.")

        meta = folder / "manifest.json.devpilot"
        if meta.is_symlink() or getattr(meta, "is_junction", lambda: False)():
            raise ValueError("Backup manifest cannot be a link.")
        if meta.is_file():
            if meta.stat().st_size > 1_000_000:
                raise ValueError("Backup manifest is too large.")
            try:
                manifest = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError("Backup manifest is invalid.") from exc
            if not isinstance(manifest, dict) or manifest.get("id") != backup_id:
                raise ValueError("Backup manifest identity check failed.")
            files = manifest.get("files")
            if not isinstance(files, dict) or not 0 < len(files) <= 20:
                raise ValueError("Backup manifest file list is invalid.")
            for path, info in files.items():
                if not isinstance(path, str) or not isinstance(info, dict):
                    raise ValueError("Backup manifest entry is invalid.")
                if not all(
                    isinstance(info.get(key), str)
                    and re.fullmatch(r"[a-f0-9]{64}", info[key])
                    for key in ("before", "after")
                ):
                    raise ValueError("Backup manifest hashes are invalid.")
        else:  # backups made by the old code have no hashes
            if not force:
                raise ValueError("Legacy backup: cannot verify it. Confirm again to force.")
            files = {
                f.relative_to(folder).as_posix(): None
                for f in folder.rglob("*")
                if f.is_file() and not f.is_symlink()
            }
            if not 0 < len(files) <= 20:
                raise ValueError("Legacy backup file list is invalid.")

        plan = []
        for path, info in files.items():
            source, target = check_path(folder, path), check_path(root, path)
            if not source.is_file() or source.is_symlink():
                raise ValueError(f"Backup file is missing or unsafe: {path}")
            data = source.read_bytes()
            if info and sha(data) != info["before"]:
                raise ValueError(f"Backup integrity check failed: {path}")
            if info and not force and (
                not target.is_file() or sha(target.read_bytes()) != info["after"]
            ):
                raise ValueError(
                    f"{path} changed after this backup was applied. Confirm again to overwrite."
                )
            plan.append((path, target, data))

        if not plan:
            raise ValueError("Backup contains no files.")

        # Capture the current state before restoring anything. If one write fails,
        # put every already-restored file back to its pre-rollback contents.
        current = [
            (path, target, target.read_bytes() if target.is_file() else None)
            for path, target, _ in plan
        ]
        attempted = []
        try:
            for path, target, data in plan:
                target.parent.mkdir(parents=True, exist_ok=True)
                # Track before writing: atomic_write can report an error after
                # the replacement has already reached the destination.
                attempted.append(path)
                atomic_write(target, data)
        except OSError as exc:
            recovery_errors = []
            for path, target, previous in reversed(current):
                if path not in attempted:
                    continue
                try:
                    if previous is None:
                        target.unlink(missing_ok=True)
                    else:
                        atomic_write(target, previous)
                except OSError:
                    recovery_errors.append(path)
            raise RuntimeError(
                f"Rollback failed. Recovery failures: {recovery_errors or 'none'}"
            ) from exc
        return [p[0] for p in plan]
