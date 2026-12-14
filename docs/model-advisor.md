# Codex Model Advisor

Use `$choose-codex-model` in a new conversation after installing the plugin.
The portable skill works with the visible picker alone. The adapter adds
automatic prompts, live discovery, decision tracking and independent checks.
Installing the plugin alone makes no changes to personal defaults or hooks.

## Install the optional macOS adapter

Use a matching checkout of the installed plugin, Python 3.15+ with SQLite,
a signed-in Codex CLI supporting the [App Server](https://learn.chatgpt.com/docs/app-server)
and [command hooks](https://learn.chatgpt.com/docs/hooks), and a logged-in
macOS desktop session. Check the official [models](https://learn.chatgpt.com/docs/models)
and [pricing](https://learn.chatgpt.com/docs/pricing) for surface availability.
Use a stable Python installation. Put `~/.local/bin` on your PATH.

From the repository root, inspect the catalog first. Review the installer
and the settings below before running the second command.

```sh
python plugins/agent-skills/scripts/codex_model_advisor.py inspect
python plugins/agent-skills/scripts/codex_model_advisor.py install --cursor
```

Omit `--cursor` to leave extensions alone. With it, the installer uses the
`cursor` CLI to add OpenAI's `openai.chatgpt` extension if missing. The
adapter uses the local Codex CLI account. Confirm the extension and app use
the same account and Codex home. Remote workspaces and clients that do not
deliver local hook events require manual evaluation.

Installation sets top-level `model = "gpt-6.2-sol"`, `model_reasoning_effort =
"low"`, `plan_mode_reasoning_effort = "medium"` and `service_tier = "default"`
(Standard) in `$CODEX_HOME/config.toml` (default `~/.codex`). Client, profile
and user overrides may take precedence. It appends command handlers to
`hooks.json` without replacing other handlers, trust entries or `notify`.
Unsupported TOML layouts fail before changes. Avoid concurrent config edits.

1. Restart Codex. Open `/hooks` in the CLI, inspect and trust the four advisor
   commands individually. Check again after updates. A new or changed command
   may be skipped until reviewed. The supervisor may warn during setup.
2. Run `codex-model-advisor doctor` and `codex-model-advisor test-notification`.
   Check macOS notification settings for the script host if no alert appears.
3. In a new thread, request a small substantive task. Expect one recommendation
   and a confirmed decision in `history`. Confirm each client separately.
   In the CLI use `/model`. In the desktop app use the model and reasoning
   control beneath the composer, opening Advanced if necessary. In Cursor
   use the Codex extension's picker. A recommendation applies to subsequent
   work and cannot switch a running inference.

Refresh the marketplace only by explicit request as described in the
[installation instructions](../README.md#install-in-codex). After a plugin
update, rerun the installer from the matching version and check `/hooks`.
Repeated installs preserve subsequent preference edits and the original restore values.

Run `codex-model-advisor uninstall` to unload the LaunchAgent, remove managed
hooks and unchanged runtime files and restore defaults still matching the
installer's values. The source entry point also accepts `uninstall`. Local
history, unrelated settings, modified files, the plugin, extensions and
Codex's own trust records remain. Reinstalling from source can repair a
missing launcher. Check a partial installation with `doctor` after fixing a
failed launchctl or extension command.

## Operation and troubleshooting

| Command | Use |
| --- | --- |
| `status` | Overall status, last supervisor heartbeat and seven-day counts |
| `doctor` | Installation, integrity, discovery, trust, synthetic round trip, quota and remediation |
| `history` | Latest decisions, incident messages, source observations and pending reviews |
| `inspect` | Visible models, input types, supported efforts, usage and execution starting points |
| `check-updates` | Explicit public reference review, including open PR numbers for changes |
| `review SOURCE SHA256 OUTCOME` | Record a pending revision as dismissed, covered, proposed, approved or deferred |
| `test-notification` | Request a native notification |

Prefix each command with `codex-model-advisor`. Times are Unix seconds.
An independent [LaunchAgent](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)
runs at login and every 1,800 seconds in the user domain. Check it with
`launchctl print "gui/$(id -u)/io.github.agent-skills.codex-model-advisor"`.
A missing heartbeat or one older than 65 minutes warrants checking the job.
The supervisor runs a synthetic turn locally and queries Codex discovery and
usage only. It never starts inference, reviews external sources or refreshes
the marketplace. It can operate when the plugin cache disappears.

- **HEALTHY** means recent confirmed evaluations and passing checks.
- **INACTIVE** means no recent confirmed work and no detected issue. Idle
  time alone causes no notification.
- **DEGRADED** means partial discovery or usage. Verify account and connectivity.
- **UNCONFIRMED** flags a missing decision on a completed relevant turn or
  a pending turn older than a day. Check the last seven days of evidence.
- **INOPERATIVE** indicates an installation, permission or supervision fault.
  Review `/hooks`, check executable paths and reinstall if necessary.

Installation failures notify immediately on detection. Transient inspection
failures need two consecutive checks. Persistent issues repeat after 24 hours
and recovery generates a single notice. A shell fallback covers failure to
launch Python. Delivery depends on macOS and user settings. Simultaneous
failures of Codex, the supervisor and notifications cannot be detected reliably.

## Evidence and privacy

`SessionStart` checks installation and heartbeat. `UserPromptSubmit` uses a
conservative English/Spanish heuristic. Brief messages and continuations can
be skipped. Ambiguous turns remain unverified. The hook passes an opaque hash
of the session and turn IDs, the current model, usage and capability data
to the skill. The skill chooses by context and calls `record TURN MODEL EFFORT`
even for an unchanged model. Use `skip TURN` only for a genuine exclusion.
If recording is blocked, `Stop` can recognize a standalone
`Advisor TURN MODEL EFFORT` receipt in the final answer. It accepts only the
pending turn and allowed pairs. `Interrupt` excludes cancelled turns.
Warnings use `systemMessage` and never request a retry. A receipt proves a
decision was supplied. It cannot establish quality or actual picker changes.

The runtime and independent incident state live in
`~/.local/share/codex-model-advisor`. SQLite lives under
`~/.local/state/codex-model-advisor`. The advisor stores opaque turn keys,
times, status, allowed choices while pending, decisions, diagnostics and public
reference metadata. It does not store prompts, responses, transcripts, project
names, account secrets or financial data. Hook text stays in memory. Codex
manages its own logs separately. The installer retains original model settings
and local executable paths in a private installation manifest.

The first relevant task after seven days or a material catalog change checks
the [versioned baseline](../plugins/agent-skills/scripts/advisor/references.json).
It includes four GitHub SKILL.md snapshots, the normalized skill section of a
public listing, and two official Markdown pages. SHA-256 identifies the content.
A null source date means no verified modification date. Calls use fixed public
URLs without task data, conditional requests where available and a shared
SQLite lease. Failed checks retry on a later task after an hour. The report
includes open PR numbers for manual comparison when changes exist. Follow
the [review procedure](../plugins/agent-skills/skills/choose-codex-model/references/review.md)
before proposing a change. Recording an outcome suppresses that revision.
No review command creates a PR or authorizes implementation.
