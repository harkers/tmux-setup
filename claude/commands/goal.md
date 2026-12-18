---
description: Set or resume a persistent autonomous goal (like codex/hermes goal) — keep delivering until complete or genuinely blocked
argument-hint: <objective> | status | pause | resume | done | abandon
allowed-tools: Read, Write, Edit, Bash, Glob, Grep, Agent, Skill, TodoWrite
---

You are running the **goal** command. A goal is a persistent objective, held in a
`GOAL.md` file in the current working directory, that you pursue autonomously across
turns — exactly like `codex goal` / `hermes goal`: you keep delivering until the
objective is genuinely complete or genuinely blocked, and you do **not** stop after
producing a plan, an audit, scaffolding or pull requests.

Argument: `$ARGUMENTS`

## 1. Dispatch on the argument

- **empty, or `resume`** → If `./GOAL.md` exists, read it and continue working toward
  it (go to §3). If it does not exist, say so and ask for an objective. Stop.
- **`status`** → Read `./GOAL.md`, print the objective, status, budget and the last few
  progress-log lines. Do **not** do any work. Stop.
- **`pause`** → Set `status: paused` in `GOAL.md`, add a log line, stop working.
- **`done` / `complete`** → Set `status: complete`, add a closing log line, give a
  one-paragraph summary of what was delivered. Stop.
- **`abandon`** → Confirm with the user first, then set `status: abandoned`. Stop.
- **anything else** → it is a new objective. If a `GOAL.md` with `status: active`
  already exists, show its objective and ask whether to replace it before overwriting.
  Otherwise create `./GOAL.md` from the template in §2 and go to §3.

## 2. GOAL.md template

```markdown
---
status: active        # active | paused | blocked | complete | abandoned
budget: none          # advisory, e.g. "~200k tokens" or "2h" — you self-monitor; there is no hard meter
created: <YYYY-MM-DD>
updated: <YYYY-MM-DD>
---

# Goal — <one-line title>

## Objective
<the full objective in the user's words, plus the measurable definition of "done">

## Scope & authority
- What is in scope / out of scope.
- Any standing authority or limits (default: obey ~/.claude/CLAUDE.md governance —
  ask before destroying data, no secrets in output, independent review before merge,
  infrastructure-discovery fail-closed).

## Progress log
- <YYYY-MM-DD HH:MM> created.
```

Write the objective faithfully. If it is vague ("build me X"), pin down the smallest
measurable "done" and record it under Objective.

## 3. Pursue the goal (the autonomous loop)

1. Re-read `GOAL.md`. If `status` is `complete`, `abandoned` or `paused`, report that
   and stop — do not resume a non-active goal without being asked.
2. Build or refresh a TodoWrite list from the objective's remaining work.
3. **Build fast — delegate to the cheapest capable subagents.** You are the
   coordinator: split the remaining work into independent pieces and dispatch them in
   parallel (up to **5 subagents at once**), picking the cheapest model that can do each
   job — **Haiku** for lookups, searches, listings and bulk edits; **Sonnet** for code;
   **Opus only** for HIGH-risk work (security, production data, gates, protected paths)
   or demonstrated need. Name the model when delegating. Each dispatch states its scope
   and acceptance check and returns **evidence, not opinions**; never hand a subagent
   secrets, credentials or unrelated repo content. Do small or clearly-serial steps
   yourself — don't spawn an agent for a one-shot check. You verify every subagent's
   evidence before accepting it, and you never delegate the independent review or
   approval of your own work.
   Do not stop to ask for approval on anything the objective and CLAUDE.md already
   authorise.
4. Append a dated one-line entry to the Progress log for each piece delivered, and bump
   `updated`.
5. Stop only when one of these is true, and set `status` accordingly:
   - **complete** — the measurable "done" is met and verified. Report it.
   - **blocked** — you hit a genuine barrier (enforced permission, missing credential,
     an owner-only decision, a destructive op that needs the ask). Set `status: blocked`,
     record the *exact* blocker and the smallest thing that would unblock it, then stop
     and surface it as one clear question.
   - you have run out of safe autonomous work for this turn (e.g. waiting on a build or
     CI). Say what you are waiting on.

Never fake completion, never self-approve a review, never bypass a gate to "finish".

## Continuous pursuit across turns

One `/goal` run is one turn. For codex-style continuous pursuit, compose with the
installed loop skill: **`/loop /goal`** re-invokes this each turn until you mark the
goal complete or blocked. `/goal status` checks in without doing work; `/goal pause`
halts the loop's work.
