<!-- Managed by harkers/repo-standards at revision fa5ca13d. Use .repo-standards.yml overrides instead of editing this header away. -->

# Model Routing Standard

Every agent harness in the Software Factory allocates models from one policy. The authoritative, version-controlled file is [`routing/model-policy.yml`](https://forge.harker.systems/vulcan/repo-standards/src/branch/main/routing/model-policy.yml) in repo-standards. Where this page and the policy file disagree, the policy file wins. Validate, resolve, render and drift-check it with `tools/model_policy.py`.

## Tiers, not model names

Work is allocated to a logical capability tier. The policy maps each tier to a provider identifier per harness, so a model is swapped centrally by changing one entry and re-rendering harness configuration.

| Tier | Use it for | Advisory budget per delegated task |
|---|---|---|
| `deterministic` | Git operations, CI polling, status checks, routine API operations, predictable file operations, known mechanical corrections. Scripts and CLIs: no model. | none |
| `mechanical` | Administration, evidence collection, repository exploration, straightforward documentation, bounded simple tasks. | 5,000 to 20,000 tokens |
| `local` | Suitable bounded implementation, testing, analysis and documentation, only within demonstrated model capability. | proportionate |
| `routine` | Routine implementation, bug fixes, feature and test development, ordinary documentation. | 5,000 to 30,000 tokens |
| `standard` | Coordination, substantive analysis, ordinary independent review. | 20,000 to 60,000 tokens |
| `complex` | Complex implementation, architecture, difficult debugging, migration assurance, data preservation, security-critical review. | 40,000 to 100,000 tokens |
| `exceptional` | Only where lower tiers are demonstrably insufficient, or exceptional assurance justifies it. | 60,000 to 150,000 tokens |

Budgets are advisory planning figures, not kill limits. The `local` tier is restricted to the task kinds and models listed under `qualified_for` in the policy, each backed by linked evidence under [model-evaluation.md](model-evaluation.md). Current qualification covers bounded deterministic coding and bounded tool use with `mlx-broker/qwen3-coder-30b-a3b-30g`; it does not qualify broad or multi-turn engineering work.

## Execution method precedes model

Apply the direct-first hierarchy in `routing/model-policy.yml`:

1. Can the task be completed correctly while preserving assurance by direct commands, existing tooling or deterministic scripts? Use the `deterministic` tier.
2. Otherwise, select the lowest-cost capable model tier.
3. Never invoke a model or agent solely to avoid writing a script or CLI pipeline.

## Rules

1. Every delegated launch names its tier, and the harness identifier that tier resolves to. A launch never inherits the coordinator's or session's model.
2. No silent fallback. A deliberate fallback to another tier or model is recorded in the issue or PR with the reason.
3. No escalation after an ordinary defect, failed test or routine review finding. Fix it at the same tier; escalate only on evidence that the tier is insufficient.
4. No agent is allocated solely to wait for CI or to poll: that is `deterministic` work.
5. Reviewer tier follows change risk (`standard` for ordinary changes, `complex` for migration, data preservation and security-critical changes), and reviewer independence is preserved as in [review.md](review.md).
6. Coordinators default to `standard`. For work that needs a model, delegate suitable tasks to cheaper tiers rather than use the more expensive coordinator session. Complete direct deterministic tasks directly. `complex` is permitted only where the orchestration itself is complex (multi-repository release coordination, architecture decisions, security-critical or data-preservation judgement); `exceptional` only with a recorded reason.
7. Use the lowest suitable reasoning effort the model supports: the tier's `effort`, never a global default of `high`.
8. Local models are used only for task kinds in `tiers.local.qualified_for`, and only for bounded, single-turn, assertion-checked subtasks; never as a harness default, primary agent or compaction/summary agent.
9. Premium and disabled-by-default routes require explicit workload authorisation and a token cap. Free/cloud routes are usable only when enabled and qualified for the task; public/synthetic data only until provider data-handling terms are verified. No automatic fallback or paid escalation.

## Enforcement is stated, not assumed

The policy records, per harness, whether the rule is enforced technically or by instruction only. An instruction is never described as enforcement.

| Harness | Enforcement | Mechanism |
|---|---|---|
| Claude Code | technical (once installed) | `PreToolUse` hook on the Agent tool rejects a launch with no explicit `model`, an alias outside the policy, or a fork (forks inherit the session model); `model:` and `effort:` frontmatter in agent definitions. The hook checks that a model is named, not that the right tier or effort was chosen. |
| OpenCode | technical | Per-agent `model` in `opencode.jsonc`; top-level `model` and `general` resolve from the policy. Drift checks reject unmanaged defaults, unqualified local use and effort drift. v2.4.1 routes resolve through the qualified zero-price catalogue; premium/subscription and OpenRouter routes remain disabled or premium. |
| Orca | technical | Role settings (`codingAgent`, `planningAgent`, `reviewAgent`), format `harness[:model][@effort]`. |
| Codex, Pi | instruction | Explicit global defaults are rendered and drift-checked: Luna for mechanical/routine, Sol for standard, Astra for complex/exceptional; local remains unmanaged. Per-task tier selection is instruction-based. |

Claude Code tool names are case-exact: the hook matches `Agent` and `Task` exactly, so a differently cased name is not an Agent launch. Residual, by design: if the hook's stdin is malformed JSON that does not contain the exact `"tool_name": "Agent"` (or `"Task"`) text, the hook fails open, so unrelated tools are never blocked by an unparseable event. Malformed input that does contain it fails closed.

The Orca `reviewAgent` role names a capability route and the harness that runs it, not a model: `render` and `check` read the model from `routing/models.example.yaml`. `validate` fails if a policy value is a literal model identifier that the catalogue also names.

Render installable configuration with `tools/model_policy.py render --harness claude-code|opencode|orca --out <dir>`, and detect drift in an installed configuration with `tools/model_policy.py check`.

## Local-only and fail-closed policy

A local-only profile denies all providers then allows only `mlx-broker`. An unavailable local route fails; it never selects a cloud route implicitly. The `opencode-model-router` plugin fallback chains are explicitly empty so the plugin does not silently substitute an unapproved provider or model.

Every external route resolves only when it is enabled, locality-compatible, provider-policy-compatible and qualified for the requested capability. Disabled, premium, unqualified or mismatched routes fail closed unless the caller supplies explicit workload authorisation and a token cap.

## Related standards

- [model-evaluation.md](model-evaluation.md): how a model earns a tier or a capability route.
- [model-residency.md](model-residency.md): how a selected local model is loaded and kept resident.
- [review.md](review.md): review stages and the capability routes (`REVIEW_FAST`, `SECURITY_REVIEW` and others). Their tiers are in the policy's `capability_routes`; their concrete models are in `routing/models.example.yaml`.
