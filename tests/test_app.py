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


@pytest.mark.parametrize("path", [".env", "../x", "/etc/passwd", "C:/x", ".git/config", "k.pem"])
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



def test_project_analysis_reports_python_syntax_and_duplicate_files(project):
    (project / "broken.py").write_text("def broken(:\n    pass\n")
    (project / "copy.js").write_text("export const value = 1;\n")
    (project / "same.js").write_text("export const value = 1;\n")
    report = c.get("/api/project/analyze").json()
    assert report["status"] == "analysis_complete"
    assert report["files_scanned"] >= 3
    assert any(item["type"] == "python_syntax_error" for item in report["findings"])
    assert any(item["type"] == "duplicate_file_content" for item in report["findings"])
    assert 0 <= report["health_score"] <= 100


def test_project_analysis_does_not_execute_project_code(project):
    marker = project / "should_not_exist.txt"
    (project / "danger.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n"
    )
    response = c.get("/api/project/analyze")
    assert response.status_code == 200
    assert not marker.exists()



def test_project_analysis_detects_python_dependencies_and_fastapi(project):
    (project / "requirements.txt").write_text(
        "fastapi>=0.115,<1\nuvicorn[standard]>=0.30\npython-dotenv>=1.0\n"
    )
    report = c.get("/api/project/analyze").json()
    assert "FastAPI" in report["frameworks"]
    assert {"fastapi", "uvicorn", "python-dotenv"}.issubset(
        set(report["dependencies"])
    )
    assert report["dependency_count"] >= 3


def test_project_analysis_combines_javascript_and_python_manifests(project):
    (project / "requirements.txt").write_text("flask>=3\n")
    (project / "package.json").write_text(json.dumps({
        "dependencies": {"react": "^19.0.0"},
        "devDependencies": {"vite": "^6.0.0"},
    }))
    report = c.get("/api/project/analyze").json()
    assert {"Flask", "React", "Vite"}.issubset(set(report["frameworks"]))
    assert {"flask", "react", "vite"}.issubset(set(report["dependencies"]))


def test_project_analysis_maps_architecture_and_python_imports(project):
    (project / "pkg").mkdir()
    (project / "pkg" / "__init__.py").write_text("")
    (project / "main.py").write_text("from pkg.missing import thing\n")
    report = c.get("/api/project/analyze").json()
    assert report["architecture"]["source_file_count"] >= 2
    assert "main.py" in report["architecture"]["entrypoints"]
    assert report["import_relationship_count"] >= 1
    assert report["broken_import_count"] >= 1
    assert any(
        item["type"] == "unresolved_local_import"
        and item["source"] == "main.py"
        for item in report["findings"]
    )


def test_project_analysis_resolves_relative_javascript_imports(project):
    (project / "src").mkdir()
    (project / "src" / "main.ts").write_text(
        'import { ok } from "./ok";\nimport { missing } from "./missing";\n'
    )
    (project / "src" / "ok.ts").write_text("export const ok = true;\n")
    report = c.get("/api/project/analyze").json()
    assert report["import_relationship_count"] >= 2
    assert report["broken_import_count"] == 1
    assert any(
        item.get("specifier") == "./missing"
        for item in report["findings"]
    )


def test_debug_analysis_identifies_python_missing_module():
    output = (
        'Traceback (most recent call last):\n'
        '  File "/workspace/app.py", line 12, in <module>\n'
        '    import missing_package\n'
        'ModuleNotFoundError: No module named "missing_package"\n'
    )
    response = post("/api/debug/analyze", output=output, command="python app.py")
    assert response.status_code == 200
    report = response.json()
    assert report["error_type"] == "missing_dependency_or_module"
    assert report["severity"] == "high"
    assert report["location"]["file"] == "/workspace/app.py"
    assert report["location"]["line"] == 12
    assert report["retryable"] is False


def test_debug_analysis_redacts_secrets_and_suggests_test_checks():
    output = "FAILED test_login.py::test_login - AssertionError: API_KEY=sk-12345678901234567890"
    response = post("/api/debug/analyze", output=output, command="pytest -q")
    assert response.status_code == 200
    report = response.json()
    assert report["error_type"] == "test_failure"
    assert report["retryable"] is True
    assert "sk-12345678901234567890" not in report["output_excerpt"]
    assert "[REDACTED]" in report["output_excerpt"]


def test_debug_analysis_rejects_empty_and_oversized_output():
    assert post("/api/debug/analyze", output="  ").status_code == 400
    assert post("/api/debug/analyze", output="x" * 12001).status_code == 413
