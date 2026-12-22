# dots-bridge Contributor Instructions

- Before adding a transport or connector path, trace the existing bridge, client, and store calls. Reuse their request and message types, authorization checks, and lifecycle operations. Keep transport-specific framing and error mapping in the connector.
- Keep request completion, cancellation, and idempotency in the existing bridge and store. Before adding state or a lock, identify the failure or race it protects. Verify that the affected transports preserve delivery and cancellation behavior when requests overlap, are repeated, or resume after a disconnect.
- Use temporary SQLite databases and fake callbacks for tests. Follow the [development checks](README.md#development) for code changes.
- For [Codex Dot reviews](docs/codex-dot-delivery-plan.md#codex-问题归属与修复范围), check the upstream baseline first. Only consider fixing upstream Codex defects that are P0 and severely impair use. Document other upstream issues without adding workarounds. Review regressions introduced by the Hook or adapter separately.

## Operations documentation

- Novia's separate operations repository is `~/.orca/bots/novia/hoho-person-workspace`. The Dots Bridge runbook is `my_services/dots-bridge/README.md` in that repository, linked from `INDEX.md`.
- For changes to deployment, configuration, verification, or recovery, keep the runbook in sync with [DEPLOYMENT.md](DEPLOYMENT.md). Distinguish tested code from the version actually deployed. Keep credentials, signed URLs, and runtime backups out of documentation changes.
