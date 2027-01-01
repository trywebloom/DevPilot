# DevPilot

Start: `powershell -ExecutionPolicy Bypass -File .\\start.ps1`

Propose changes, review the diff, apply, restore backups, run detected commands and preview static sites.

## Security notes

- DevPilot binds its web server to `127.0.0.1`; do not change this to `0.0.0.0`, expose the port through a tunnel, or put it on a public network.
- The local API has no user authentication. Any untrusted process already running as your Windows user may be able to call it.
- Project files and AI-generated proposals are untrusted input. Review every diff before applying it.
- Terminal commands run with your Windows user permissions, not in a sandbox. A package script can execute arbitrary code and may read files or use credentials available to your account. Read the command and its lifecycle hooks before approving it.
- Secret scanning reduces accidental disclosure but is heuristic; never place live credentials in project files that may be sent to an AI provider.

Tests: `pip install pytest httpx`, then `python -m pytest -q tests`
