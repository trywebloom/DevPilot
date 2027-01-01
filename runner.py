"""Runs only detected commands, after the user approves the exact text."""
import atexit, json, os, re, shutil, signal, subprocess, sys, threading, uuid
from collections import deque
import safe_files

JOBS = {}
PRIVATE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.I)


def detect(root):
    found = {}
    folders = [root] + sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink()
                              and p.name not in safe_files.BLOCKED_DIRS and not p.name.startswith("."))
    for folder in folders[:30]:
        where = folder.relative_to(root).as_posix()
        def add(argv, detail, server=False):
            text = " ".join(["python" if argv[0] == sys.executable else argv[0], *argv[1:]])
            key = f"{where}: {text}"
            found[key] = {"id": key, "cwd": folder, "argv": argv, "command": text,
                          "folder": where, "detail": detail, "server": server}
        try:
            scripts = json.loads((folder / "package.json").read_text("utf-8-sig")).get("scripts", {})
        except (OSError, ValueError, AttributeError):
            scripts = {}
        tool = "pnpm" if (folder / "pnpm-lock.yaml").exists() else "yarn" if (folder / "yarn.lock").exists() else "npm"
        for name, body in scripts.items():
            if re.fullmatch(r"[\w:.-]+", name):
                add([tool, "run", name], str(body), name in ("dev", "start", "serve", "preview"))
        if (folder / "tests").is_dir() and any((folder / "tests").glob("test*.py")):
            add([sys.executable, "-m", "pytest", "-q"], "Python tests")
        if (folder / "index.html").is_file():
            add([sys.executable, "-u", "-m", "http.server", "5500", "--bind", "127.0.0.1"], "Static preview", True)
    return found


def stop(job_id):
    job = JOBS[job_id]
    proc = job["proc"]
    if proc.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)


def start(root, command_id, shown):
    cmd = detect(root).get(command_id)
    if not cmd or shown != f"{cmd['command']} | {cmd['detail']}":
        raise ValueError("Command changed or is not allowed. Refresh the list.")
    if sum(j["proc"].poll() is None for j in JOBS.values()) >= 3:
        raise ValueError("Three commands are already running. Stop one first.")
    exe = cmd["argv"][0] if cmd["argv"][0] == sys.executable else shutil.which(cmd["argv"][0])
    if not exe:
        raise ValueError(f"{cmd['argv'][0]} is not installed or not on PATH.")
    env = {k: v for k, v in os.environ.items() if not PRIVATE.search(k) and k != "DEVPILOT_PROJECT_ROOT"}
    proc = subprocess.Popen([exe, *cmd["argv"][1:]], cwd=cmd["cwd"], env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            start_new_session=os.name != "nt")
    job_id = uuid.uuid4().hex[:8]
    job = JOBS[job_id] = {"proc": proc, "out": deque(maxlen=400), "command": cmd["command"], "timed_out": False}
    threading.Thread(target=lambda: job["out"].extend(l[:2000] for l in proc.stdout), daemon=True).start()
    if not cmd["server"]:
        def expire():
            if proc.poll() is None:
                job["timed_out"] = True
                stop(job_id)
        timer = threading.Timer(180, expire)
        timer.daemon = True
        timer.start()
    return job_id


def status(job_id):
    job = JOBS[job_id]
    return {"command": job["command"], "exit_code": job["proc"].poll(), "timed_out": job["timed_out"],
            "output": "".join(list(job["out"]))}


atexit.register(lambda: [stop(j) for j in list(JOBS)])
