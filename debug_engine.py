"""Read-only diagnostics for captured command/test output.

This module never runs commands or modifies project files. Its suggestions are
heuristics and must be reviewed before any code change is proposed or applied.
"""
import re

MAX_OUTPUT = 12000

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password)\b(\s*[:=]\s*)([^\s,;]+)"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
)


def _redact(text):
    text = str(text)[:MAX_OUTPUT]
    text = _SECRET_PATTERNS[0].sub(r"\1\2[REDACTED]", text)
    for pattern in _SECRET_PATTERNS[1:]:
        text = pattern.sub("[REDACTED TOKEN]", text)
    return text


def _location(text):
    patterns = (
        re.compile(r'File "([^"]+)", line (\d+)(?:, in ([^\n]+))?'),
        re.compile(r"((?:[A-Za-z]:)?[^:\n]+):(\d+):(\d+)"),
    )
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            groups = match.groups()
            return {
                "file": groups[0],
                "line": int(groups[1]),
                "column": int(groups[2]) if len(groups) > 2 and groups[2] and groups[2].isdigit() else None,
                "function": groups[2] if len(groups) > 2 and not (groups[2] or "").isdigit() else None,
            }
    return None


def analyze_output(output, command=""):
    if not isinstance(output, str) or not output.strip():
        raise ValueError("Provide captured terminal or test output.")
    safe_output = _redact(output)
    lower = safe_output.lower()
    command = _redact(command)[:300]

    result = {
        "status": "analysis_complete",
        "command": command,
        "error_type": "unknown",
        "severity": "info",
        "summary": "No recognised error pattern was found in the supplied output.",
        "probable_causes": [],
        "suggested_checks": [
            "Review the complete command output and identify the first error, not only the final summary.",
            "Confirm the command was run from the intended project directory.",
        ],
        "location": _location(safe_output),
        "retryable": False,
        "limitations": [
            "This is read-only, pattern-based diagnosis; it does not execute commands or inspect files.",
            "Probable causes are suggestions, not confirmed root causes.",
            "Review all proposed changes and approve them separately before applying.",
        ],
        "output_excerpt": safe_output[-2400:],
    }

    rules = [
        (("modulenotfounderror", "no module named", "cannot find module", "module not found"),
         "missing_dependency_or_module", "high",
         "A required package or local module could not be resolved.",
         ["A dependency may not be installed in the active environment.", "A package name, import path, or working directory may be incorrect."],
         ["Check the exact missing module name.", "Verify the active virtual environment and declared dependency manifest.", "For local imports, verify the file path and package initialisation."]),
        (("syntaxerror", "invalid syntax", "unexpected token"),
         "syntax_error", "high",
         "The runtime or parser encountered invalid source syntax.",
         ["A recent edit may have introduced a syntax error.", "The source may use syntax unsupported by the configured runtime."],
         ["Inspect the reported file and line.", "Check nearby brackets, quotes, indentation, and language/runtime version."]),
        (("assertionerror", "failed", "failures="),
         "test_failure", "medium",
         "A test assertion or expected behaviour did not pass.",
         ["The implementation may differ from the test's expected result.", "The test may depend on environment, fixture, or test data."],
         ["Find the first failing test and compare expected versus actual values.", "Re-run the single failing test after reviewing the cause.", "Check whether the failure is a regression or an outdated expectation."]),
        (("nameerror", "is not defined", "referenceerror"),
         "undefined_name", "high",
         "The code references a name that is not defined in the current scope.",
         ["A variable or function may be misspelled, out of scope, or not imported."],
         ["Check spelling and scope at the reported location.", "Verify the required import or declaration executes before use."]),
        (("typeerror", "attributeerror"),
         "type_or_attribute_error", "medium",
         "An operation or attribute is not supported by the value received.",
         ["The value may have an unexpected type or may be null/None.", "An API or object shape may differ from what the code expects."],
         ["Inspect the value and type at the reported location.", "Check API response shapes and optional/null values."]),
        (("permissionerror", "permission denied", "access is denied"),
         "permission_error", "high",
         "The process does not have the required access to a resource.",
         ["The current user may not have permission.", "A file may be locked or protected."],
         ["Verify the target path and intended permissions.", "Avoid broad permission changes; use the least access required."]),
        (("filenotfounderror", "no such file or directory", "enoent"),
         "missing_file", "medium",
         "A referenced file or directory could not be found.",
         ["The path may be incorrect or relative to a different working directory.", "A generated file or dependency may be missing."],
         ["Check the exact path and command working directory.", "Confirm the required file is present and tracked or generated as expected."]),
        (("connectionrefusederror", "econnrefused", "failed to fetch"),
         "connection_error", "medium",
         "A network request or local service connection was refused.",
         ["The target service may not be running or may be listening on another port.", "The configured host, port, or URL may be incorrect."],
         ["Check service status and the configured host/port.", "Verify the URL and whether a local server is expected to be running."]),
        (("address already in use", "eaddrinuse"),
         "port_in_use", "medium",
         "The requested network port is already occupied.",
         ["Another process may already be using the port."],
         ["Check which process owns the port.", "Use the project's configured port or stop only a process you recognise."]),
        (("timeouterror", "timed out", "timeout"),
         "timeout", "medium",
         "The operation exceeded its allowed time.",
         ["The service may be slow or unresponsive.", "The task may require more time or may be waiting on an external dependency."],
         ["Identify which operation stalled.", "Check service health and dependency availability before retrying."]),
        (("npm err!", "pnpm err!", "yarn error"),
         "package_manager_error", "medium",
         "The package manager reported an installation or script error.",
         ["A dependency, lockfile, registry, or package script may be misconfigured."],
         ["Read the first specific error above the package-manager summary.", "Check the package manager and lockfile used by this project."]),
    ]

    for needles, kind, severity, summary, causes, checks in rules:
        if any(needle in lower for needle in needles):
            result.update(
                error_type=kind,
                severity=severity,
                summary=summary,
                probable_causes=causes,
                suggested_checks=checks,
                retryable=kind in {"test_failure", "connection_error", "timeout", "package_manager_error"},
            )
            break

    if result["error_type"] == "unknown" and ("traceback (most recent call last)" in lower or re.search(r"\b(error|exception):", lower)):
        result.update(
            error_type="unclassified_exception",
            severity="medium",
            summary="An exception was reported, but it did not match a supported diagnostic pattern.",
            probable_causes=["The exception may be application-specific or use an unsupported error format."],
            suggested_checks=["Inspect the final exception line and the first application frame in the traceback."],
        )

    return result
