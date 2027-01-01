"""Runs detected project commands only after explicit approval."""
import atexit
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from collections import deque

import safe_files

JOBS = {}
MAX_HISTORY = 50
MAX_RUNNING = 3
PRIVATE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.I)


def detect(root):
    found = {}
    folders = [root] + sorted(
        p for p in root.iterdir()
        if p.is_dir() and not p.is_symlink()
        and p.name not in safe_files.BLOCKED_DIRS
        and not p.name.startswith(".")
    )
    for folder in folders[:30]:
        where = folder.relative_to(root).as_posix()

        def add(argv, detail, server=False):
            command = " ".join(
                ["python" if argv[0] == sys.executable else argv[0], *argv[1:]]
            )
            key = f"{where}: {command}"
            found[key] = {
                "id": key,
                "cwd": folder,
                "argv": argv,
                "command": command,
                "folder": where,
                "detail": detail,
                "server": server,
            }

        try:
            package = json.loads(
                (folder / "package.json").read_text("utf-8-sig")
            )
            scripts = package.get("scripts", {})
            if not isinstance(scripts, dict):
                scripts = {}
        except (OSError, ValueError, AttributeError):
            scripts = {}

        tool = (
            "pnpm" if (folder / "pnpm-lock.yaml").exists()
            else "yarn" if (folder / "yarn.lock").exists()
            else "npm"
        )
        for name, body in scripts.items():
            if not isinstance(name, str) or not re.fullmatch(r"[\w:.-]+", name):
                continue
            # npm-compatible runners can execute pre<script> and post<script>
            # hooks implicitly. Include those commands in the approval display.
            hooks = []
            for hook_name in (f"pre{name}", f"post{name}"):
                if hook_name in scripts:
                    hooks.append(f"{hook_name}: {scripts[hook_name]}")
            detail = str(body)
            if hooks:
                detail += " | ALSO RUNS: " + " | ".join(hooks)
            add(
                [tool, "run", name],
                detail,
                name in ("dev", "start", "serve", "preview"),
            )

        if (folder / "tests").is_dir() and any(
            (folder / "tests").glob("test*.py")
        ):
            add([sys.executable, "-m", "pytest", "-q"], "Python tests")
        if (folder / "index.html").is_file():
            add(
                [sys.executable, "-u", "-m", "http.server", "5500",
                 "--bind", "127.0.0.1"],
                "Static preview",
                True,
            )
    return found


def _prune_jobs():
    """Keep a bounded history without evicting active processes."""
    completed = [
        job_id for job_id, job in JOBS.items()
        if job["proc"].poll() is not None
    ]
    excess = len(completed) - MAX_HISTORY
    for job_id in completed[:max(0, excess)]:
        JOBS.pop(job_id, None)


def stop(job_id):
    job = JOBS[job_id]
    proc = job["proc"]
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=15,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def start(root, command_id, shown):
    cmd = detect(root).get(command_id)
    if not cmd or shown != f"{cmd['command']} | {cmd['detail']}":
        raise ValueError("Command changed or is not allowed. Refresh the list.")
    if sum(j["proc"].poll() is None for j in JOBS.values()) >= MAX_RUNNING:
        raise ValueError(
            f"{MAX_RUNNING} commands are already running. Stop one first."
        )
    exe = (
        cmd["argv"][0]
        if cmd["argv"][0] == sys.executable
        else shutil.which(cmd["argv"][0])
    )
    if not exe:
        raise ValueError(f"{cmd['argv'][0]} is not installed or not on PATH.")

    env = {
        key: value for key, value in os.environ.items()
        if not PRIVATE.search(key) and key != "DEVPILOT_PROJECT_ROOT"
    }
    proc = subprocess.Popen(
        [exe, *cmd["argv"][1:]],
        cwd=cmd["cwd"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=os.name != "nt",
    )
    job_id = uuid.uuid4().hex[:8]
    job = JOBS[job_id] = {
        "proc": proc,
        "out": deque(maxlen=400),
        "command": cmd["command"],
        "timed_out": False,
    }
    threading.Thread(
        target=lambda: job["out"].extend(line[:2000] for line in proc.stdout),
        daemon=True,
    ).start()

    if not cmd["server"]:
        def expire():
            if proc.poll() is None:
                job["timed_out"] = True
                try:
                    stop(job_id)
                except (OSError, subprocess.SubprocessError):
                    pass

        timer = threading.Timer(180, expire)
        timer.daemon = True
        timer.start()

    _prune_jobs()
    return job_id


def status(job_id):
    job = JOBS[job_id]
    return {
        "command": job["command"],
        "exit_code": job["proc"].poll(),
        "timed_out": job["timed_out"],
        "output": "".join(list(job["out"])),
    }


atexit.register(lambda: [stop(job_id) for job_id in list(JOBS)])
