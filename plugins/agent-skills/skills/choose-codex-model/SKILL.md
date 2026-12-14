---
name: choose-codex-model
description: Recommend a Codex model and reasoning effort for a new substantive task, significant change of scope, or explicit model or usage question. Use the current turn's advisor context when present. Skip routine acknowledgments and unchanged continuations.
license: MIT
---

# Choose a model and effort

Evaluate once before expensive work. Respect the user's explicit model, effort,
speed and budget. Never switch the active inference, start another inference,
rewrite settings, delegate, spend credits or change task permissions to route
work. Reuse current evidence. Ask only if an answer could change the choice.

## Assess the actual task

Use the requested deliverable, acceptance criteria, risk of rework and available
tests. Reuse relevant context from these skills when available and in scope:

- `project-kanban-workflow` for the card, dependencies and evidence of completion.
- `repo-change-workflow` for the requested stages and verification.
- `multi-repo-coordination` for shared interfaces, sequencing and rollback risk.

Do not fetch a board, scan every repository or restart a workflow solely to
choose a model. A short request to implement a complex plan can be high risk.
Skip small clarifications, interrupted work and unchanged follow-ups. If a
hook marked one pending, use its skip instruction only for a genuine exclusion.

## Choose

Use the current hook's visible catalog, modalities, supported efforts, usage
and suggested starting points. Without it, use `codex-model-advisor inspect`
if installed, or the visible picker and usage controls. Treat missing or stale
information as unknown. Never present an unavailable model as available. If
an explicit choice is unavailable, explain and ask before substituting.

Read an optional `.agents/skills-config/agent-skills/choose-codex-model.toml`
for this repository when preferences were not supplied. See `config-options.json`.
Default to Standard speed and GPT-6.2 Sol at Low for execution or Medium for
Plan. Match the main constraint:

| Work | Preferred model | Effort |
| --- | --- | --- |
| Clear repetitive edits or transformations | GPT-6 Luna | Low to Medium |
| UI, images or visual inspection | GPT-6.1 Terra | Low to Medium |
| Everyday features, tests, bounded fixes | GPT-6.2 Sol | Low to Medium |
| Architecture, coupled decisions or difficult debugging | GPT-6.3 Astra | Low to High |

Adjust effort independently. Prefer High for unresolved, costly failure modes.
For a missing preference consider other visible models with the needed inputs
and effort. Keep a suitable current model when switching would waste context.
Verify client-specific limits. Prefer current [model guidance](https://learn.chatgpt.com/docs/models)
and [plan details](https://learn.chatgpt.com/docs/pricing) when policy is in doubt.

Warn if the weekly fraction used exceeds elapsed time. At or below the reserve
(default 20% remaining in either window), trim effort and repeated reads first.
Use Luna for separable routine work. Preserve critical verification and enough
reasoning to avoid expensive retries. At exhaustion explain the limit before
costly work. Never estimate exact savings or assume API usage is included.

## Report and confirm

Give one short recommendation in the user's language, even when staying put.
Include model, effort, reason, verified plan and remaining windows if known,
plus any pacing or reserve warning. For example:

> 🟢 **GPT-6.2 Sol · Medium**
> A bounded implementation with existing tests. Plus · 5 h 91% · weekly 95%.

Follow the current hook's recording instructions immediately, including for
a keep decision. Use only its opaque turn key and listed model and effort
identifiers. During a catalog outage, use manual choices only after verifying
the pair in the picker. Never send task text to the recorder. If recording fails, use
the hook's final receipt when possible. Explain missing evidence briefly and
continue without retrying inference. Never claim confirmation based on hook
activation alone.

When switching is worthwhile, pause before expensive work and give the exact
model and effort for `/model` in the CLI or the model and reasoning control
under the composer in the app or extension. Resume on the user's choice.
Do not interrupt authorized work merely because monitoring failed.

Only when the advisor flags a pending source review or the user requests it,
read [review guidance](references/review.md). Keep maintenance separate from
the current task.
