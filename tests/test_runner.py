import json
from pathlib import Path

import runner


def test_detect_shows_implicit_pre_and_post_script_hooks(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({
            "scripts": {
                "prebuild": "echo prepare",
                "build": "npm run compile",
                "postbuild": "echo cleanup",
            }
        }),
        encoding="utf-8",
    )

    commands = runner.detect(tmp_path)
    build = next(item for item in commands.values() if item["argv"][-1] == "build")

    assert "npm run compile" in build["detail"]
    assert "prebuild: echo prepare" in build["detail"]
    assert "postbuild: echo cleanup" in build["detail"]


def test_detect_ignores_invalid_script_names(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"build": "vite build", "bad name": "echo unsafe"}}),
        encoding="utf-8",
    )

    commands = runner.detect(tmp_path)

    assert any(item["argv"][-1] == "build" for item in commands.values())
    assert not any("bad name" in item["command"] for item in commands.values())


def test_prune_jobs_keeps_only_recent_completed_jobs(monkeypatch):
    class Finished:
        def poll(self):
            return 0

    class Running:
        def poll(self):
            return None

    monkeypatch.setattr(runner, "JOBS", {
        f"done{i}": {"proc": Finished()} for i in range(runner.MAX_HISTORY + 5)
    } | {"active": {"proc": Running()}})

    runner._prune_jobs()

    assert len(runner.JOBS) == runner.MAX_HISTORY + 1
    assert "active" in runner.JOBS
    assert "done0" not in runner.JOBS
    assert f"done{runner.MAX_HISTORY + 4}" in runner.JOBS
