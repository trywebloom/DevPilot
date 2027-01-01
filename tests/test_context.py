from pathlib import Path

import context


def test_redacts_quoted_and_unquoted_secret_assignments(tmp_path):
    source = tmp_path / "settings.js"
    source.write_text(
        'const API_KEY = "quoted-secret-value";\n'
        'GEMINI_API_KEY=unquoted-secret-value\n'
        '{ "clientSecret": "json-secret-value" }\n'
        'Authorization: Bearer abc.def.ghi\n',
        encoding="utf-8",
    )

    result = context.build(tmp_path)["context"]

    for secret in (
        "quoted-secret-value",
        "unquoted-secret-value",
        "json-secret-value",
        "abc.def.ghi",
    ):
        assert secret not in result
    assert "[REDACTED]" in result


def test_redacts_private_key_blocks_and_known_token_formats(tmp_path):
    source = tmp_path / "config.py"
    source.write_text(
        "PRIVATE_KEY = '''-----BEGIN RSA PRIVATE KEY-----\\n"
        "private-material-value\\n"
        "-----END RSA PRIVATE KEY-----'''\n"
        "token = 'ghp_123456789012345678901234567890123456'\n",
        encoding="utf-8",
    )

    result = context.build(tmp_path)["context"]

    assert "private-material-value" not in result
    assert "ghp_123456789012345678901234567890123456" not in result
    assert "[REDACTED PRIVATE KEY BLOCK]" in result


def test_context_scan_obeys_file_and_byte_limits(tmp_path, monkeypatch):
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text("print('ok')", encoding="utf-8")

    monkeypatch.setattr(context, "MAX_SCAN_FILES", 2)
    monkeypatch.setattr(context, "MAX_SCAN_BYTES", 1000)

    result = context.build(tmp_path)

    assert len(result["files"]) == 2
    assert set(result["files"]) == {"a.py", "b.py"}


def test_redacts_dotted_environment_and_database_credentials(tmp_path):
    source = tmp_path / "client.js"
    source.write_text(
        'const a = process.env.API_KEY = "process-secret-value";\n'
        'config.service_role = "service-role-secret";\n'
        'import.meta.env.DATABASE_URL = "postgres://user:password@host/db";\n',
        encoding="utf-8",
    )

    result = context.build(tmp_path)["context"]

    for secret in (
        "process-secret-value",
        "service-role-secret",
        "postgres://user:password@host/db",
    ):
        assert secret not in result
