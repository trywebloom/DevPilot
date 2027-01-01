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
