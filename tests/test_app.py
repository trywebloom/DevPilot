import json, os, sys, tempfile
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["DEVPILOT_PROJECT_ROOT"] = tempfile.mkdtemp()
import app as A, providers
from fastapi.testclient import TestClient

c = TestClient(A.app, base_url="http://127.0.0.1")


@pytest.fixture(autouse=True)
def project(tmp_path, monkeypatch):
    root, backups = tmp_path / "p", tmp_path / "b"
    root.mkdir(); backups.mkdir()
    (root / "a.html").write_bytes(b"<h1>\r\nold\r\n</h1>\r\n")
    (root / ".env").write_text("K=1")
    monkeypatch.setattr(A, "PROJECT_ROOT", root)
    monkeypatch.setattr(A, "BACKUP_ROOT", backups)
    return root


CHANGE = [{"path": "a.html", "action": "modify", "old_code": "<h1>\nold", "new_code": "<h1>\nnew"}]
post = lambda url, **body: c.post(url, json=body)


def apply_():
    p = post("/api/project/diff-preview", changes=CHANGE).json()["previews"]
    assert "+new" in p[0]["diff"]
    return post("/api/project/apply", changes=CHANGE, approved=True, hashes={"a.html": p[0]["sha256"]})


def test_basic_routes():
    for url in ("/", "/api/health", "/api/config", "/api/project/scan", "/api/project/context"):
        assert c.get(url).status_code == 200, url
    assert post("/api/project/read", path="a.html").status_code == 200


@pytest.mark.parametrize("path", [".env", "../x", "/etc/passwd", "C:/x", ".git/config", "k.pem", "manifest.json.devpilot"])
def test_blocked_paths(path):
    assert post("/api/project/read", path=path).status_code == 403


def test_apply_and_rollback(project):
    original = (project / "a.html").read_bytes()
    assert post("/api/project/apply", changes=CHANGE).status_code == 403
    bid = apply_().json()["backup_id"]
    assert (project / "a.html").read_bytes() == original.replace(b"old", b"new")
    assert post("/api/project/rollback", backup_id=bid, approved=True).status_code == 200
    assert (project / "a.html").read_bytes() == original
    assert post("/api/project/rollback", backup_id=bid, approved=True).status_code == 409


def test_stale_duplicate_missing_malformed():
    r = post("/api/project/apply", changes=CHANGE, approved=True, hashes={"a.html": "0"})
    assert r.status_code == 409
    for bad in (CHANGE * 2, [{**CHANGE[0], "path": "no.html"}], []):
        assert post("/api/project/diff-preview", changes=bad).status_code == 400
    assert post("/api/project/apply", changes="x").status_code == 422



def test_rollback_recovers_if_a_restore_write_fails(project, monkeypatch):
    # Apply a normal change so a verified backup exists.
    target = project / "a.html"

    real_atomic_write = A.safe_files.atomic_write
    calls = {"count": 0}

    def fail_on_second_write(path, data):
        calls["count"] += 1
        result = real_atomic_write(path, data)
        if calls["count"] == 2:
            raise OSError("simulated disk failure after replacement")
        return result

    # A two-file backup is needed to exercise partial multi-file recovery.
    second = project / "b.html"
    second.write_text("before", encoding="utf-8")
    changes = [
        {"path": "a.html", "action": "modify", "old_code": "<h1>\nold",
         "new_code": "<h1>\nchanged"},
        {"path": "b.html", "action": "modify", "old_code": "before",
         "new_code": "after"},
    ]
    previews = post("/api/project/diff-preview", changes=changes).json()["previews"]
    hashes = {item["path"]: item["sha256"] for item in previews}
    applied = post("/api/project/apply", changes=changes, approved=True, hashes=hashes)
    assert applied.status_code == 200
    bid = applied.json()["backup_id"]

    monkeypatch.setattr(A.safe_files, "atomic_write", fail_on_second_write)
    with pytest.raises(RuntimeError, match="Rollback failed"):
        A.safe_files.rollback(A.PROJECT_ROOT, A.BACKUP_ROOT, bid)

    assert target.read_bytes() == b"<h1>\r\nchanged\r\n</h1>\r\n"
    assert second.read_text(encoding="utf-8") == "after"


def test_ai_routes_with_fake_provider(monkeypatch):
    reply = "```json\n" + json.dumps({"summary": "s", "changes": CHANGE}) + "\n```"
    monkeypatch.setattr(providers, "ask", lambda s, p: reply)
    assert post("/api/project/propose", task="t").json()["proposal"]["changes"] == CHANGE
    assert post("/api/chat", message="hi").status_code == 200
    monkeypatch.setattr(providers, "ask", lambda s, p: "nonsense")
    assert post("/api/project/propose", task="t").status_code == 502


def test_origin_and_host_blocked():
    assert c.get("/api/health", headers={"origin": "http://evil.test"}).status_code == 403
    assert c.get("/api/health", headers={"host": "evil.test"}).status_code == 400


def test_terminal(project):
    import time
    (project / "tests").mkdir()
    (project / "tests" / "test_x.py").write_text("def test_x():\n    assert False\n")
    cmd = c.get("/api/terminal/commands").json()[0]
    body = {"command_id": cmd["id"], "shown": f"{cmd['command']} | {cmd['detail']}"}
    assert post("/api/terminal/run", **body).status_code == 403
    assert post("/api/terminal/run", **{**body, "shown": "x"}, approved=True).status_code == 409
    job = post("/api/terminal/run", **body, approved=True).json()["job_id"]
    for _ in range(100):
        s = c.get(f"/api/terminal/jobs/{job}").json()
        if s["exit_code"] is not None and "failed" in s["output"]:
            break
        time.sleep(0.1)
    assert s["exit_code"] == 1 and "failed" in s["output"]
    assert c.get("/api/project/backups").json() == []


def test_rollback_rejects_tampered_manifest_identity(project):
    bid = apply_().json()["backup_id"]
    manifest_path = A.BACKUP_ROOT / bid / "manifest.json.devpilot"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["id"] = "20270101_000000_deadbeef"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    response = post(
        "/api/project/rollback",
        backup_id=bid,
        approved=True,
    )

    assert response.status_code == 409
    assert "identity check failed" in response.json()["detail"]


def test_failed_backup_staging_leaves_no_partial_backup(project, monkeypatch):
    original = (project / "a.html").read_bytes()
    real_write_bytes = Path.write_bytes

    def fail_staging_write(path, data):
        if ".tmp-" in path.parent.name:
            raise OSError("simulated backup disk failure")
        return real_write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_staging_write)
    response = apply_()

    assert response.status_code == 500
    assert (project / "a.html").read_bytes() == original
    assert c.get("/api/project/backups").json() == []
    assert list(A.BACKUP_ROOT.iterdir()) == []


def test_apply_recovers_if_write_raises_after_replacement(project, monkeypatch):
    second = project / "b.html"
    second.write_text("before", encoding="utf-8")
    changes = [
        {"path": "a.html", "action": "modify", "old_code": "<h1>\nold",
         "new_code": "<h1>\nchanged"},
        {"path": "b.html", "action": "modify", "old_code": "before",
         "new_code": "after"},
    ]
    previews = post("/api/project/diff-preview", changes=changes).json()["previews"]
    hashes = {item["path"]: item["sha256"] for item in previews}
    original_a = (project / "a.html").read_bytes()
    original_b = second.read_bytes()

    real_atomic_write = A.safe_files.atomic_write
    calls = {"count": 0}

    def fail_after_second_replace(path, data):
        calls["count"] += 1
        result = real_atomic_write(path, data)
        if calls["count"] == 2:
            raise OSError("simulated disk failure after replacement")
        return result

    monkeypatch.setattr(A.safe_files, "atomic_write", fail_after_second_replace)
    response = post(
        "/api/project/apply",
        changes=changes,
        approved=True,
        hashes=hashes,
    )

    assert response.status_code == 500
    assert (project / "a.html").read_bytes() == original_a
    assert second.read_bytes() == original_b
    assert len(c.get("/api/project/backups").json()) == 1
