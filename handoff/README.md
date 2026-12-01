# BAT Agent Lab v0.10.1

[Download the v0.10.1 migration ZIP](https://github.com/XiaoyangSu-Sam/BAT-Agent-Workbench/raw/refs/heads/portable-v0.10.1/handoff/BAT-Agent-migration-v0.10.1.zip)

This cumulative update includes chat projects, document reading and request checklists from v0.10.0 along with local agent discovery and editing. BAT reads `.github/agent.md` and `.claude/agent.md` in the selected workspace.

Place the downloaded ZIP in the receiving checkout's root. Open that checkout in VS Code and paste the [English Copilot instructions](COPILOT.txt). The receiving machine can complete the migration offline with its existing Python. Apply M6 to v0.10.0 or M5 followed by M6 to v0.9.0. After merging the required files into the destination repository, verify a fresh checkout with the transfer materials unavailable.

The archive's SHA256 is `2aef8973203804d2142856fa03cd616088ad595ffe18f65b1adba814eb3bba0f`. [Checksum](BAT-Agent-migration-v0.10.1.zip.sha256) · [Migration procedure](../docs/updates/v0.10.1.md)
