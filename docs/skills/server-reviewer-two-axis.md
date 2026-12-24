---
name: server-reviewer-two-axis
description: Parallel two-axis code review (Standards and Spec) for projectbluefin/server PRs. Run during Gate 2 of server-reviewer before cluster KVM verification.
metadata:
  type: reference
  status: stable
  last_updated: "2026-12-24"
---

# Server Reviewer — Two-Axis Review

Reference for [`server-reviewer.md`](server-reviewer.md). Evaluates each change along two independent axes using **parallel sub-agents with fresh context windows**:

- **Standards** — does the code conform to `projectbluefin/server` documented standards, base-OS minimalism, and the Fowler smell baseline?
- **Spec** — does the code faithfully implement the originating issue / PR / spec?

## Why two axes

A change can pass one axis and fail the other:

- Follows every standard but implements the wrong thing → **Standards pass, Spec fail.**
- Does exactly what the issue asked but breaks repo rules → **Spec pass, Standards fail.**

Reporting them separately stops one axis from masking the other.

---

## Process

### 1. Pin the fixed point

Resolve the comparison base (`origin/main` for PRs, or a supplied commit/branch/tag):

```bash
git rev-parse <fixed-point>
git log <fixed-point>..HEAD --oneline
git diff --merge-base <fixed-point>
git ls-files --others --exclude-standard
```

Confirm `<fixed-point>` resolves and the diff is non-empty before spawning sub-agents.

### 2. Identify the spec source

Check in order:

1. Issue references in commit messages or PR body (`#123`, `Closes #45`) — fetch via `gh issue view <N>`.
2. The PR body itself (`gh pr view <N> --json title,body`).
3. A spec file under `docs/` or `specs/` matching the branch or feature.
4. If none exists, skip the **Spec** sub-agent and record `"no spec available"`.

### 3. Identify the standards sources

Include every applicable documented source:

- `AGENTS.md` (all 6 hard rules: FSDK-only, no `platform.bst`, no `x86_64_v3`, `systemd-sysinstall`-native, sysext-only for k8s/ZFS/runtimes, dm-verity `/usr` pinned by `usrhash=`, one canonical source per fact).
- `CONTEXT.md` (canonical domain terminology).
- Matching skill file(s) routed via [`index.md`](index.md).
- `elements/bluefin-server/os-base.bst` (base-OS minimalism: POSIX `sh`, `sed`, `grep` only — NO `awk`, NO `find`/`findutils`).
- `python3 .github/scripts/docs-checks.py` line budgets (target ≤ 300 lines per skill, hard cap 500).

On top of repo standards, **Standards** always carries this **Fowler smell baseline** (*Refactoring*, ch. 3), bound by two rules:

- **The repo overrides.** A documented repo standard wins; suppress any smell it endorses.
- **Always a judgement call.** Label each smell as a heuristic (`possible Feature Envy`), never a hard violation. Skip anything tooling already enforces.

Baseline smells (*what it is* → *how to fix*):

- **Mysterious Name**: name doesn't reveal what it does or holds → rename it; if no honest name comes, the design is murky.
- **Duplicated Code**: same logic shape in more than one hunk or file → extract the shared shape, call it from both.
- **Feature Envy**: method reaches into another object's data more than its own → move it onto the data it envies.
- **Data Clumps**: same few fields/params keep travelling together → bundle into one type, pass that.
- **Primitive Obsession**: primitive/string standing in for a domain concept → give it its own small type.
- **Repeated Switches**: same `switch`/`if`-cascade on the same type recurs → replace with polymorphism or a shared map.
- **Shotgun Surgery**: one logical change scatters edits across many files → gather what changes together into one module.
- **Divergent Change**: one file/module edited for unrelated reasons → split so each changes for one reason.
- **Speculative Generality**: abstraction, params, or hooks added for needs the spec lacks → delete it; inline back.
- **Message Chains**: long `a.b().c().d()` navigation → hide the walk behind one method on the first object.
- **Middle Man**: class/function mostly delegates onward → cut it, call the real target direct.
- **Refused Bequest**: subclass/implementer ignores or overrides most of what it inherits → drop inheritance, use composition.

### 4. Spawn both sub-agents in parallel

Issue both sub-agent calls together, each starting with a **fresh context window**:

- **Standards sub-agent prompt** includes both diff commands, the commit list, the standards-source files from step 3, the base-OS binary constraint, **and the full 12-smell baseline pasted inline**:
  > Report, per file/hunk where relevant: (a) every place the diff violates a documented standard, citing file + rule; (b) every binary called at runtime by scripts/units/generators that is absent from `elements/bluefin-server/os-base.bst`; and (c) any baseline smell you spot, naming it and quoting the hunk. Distinguish hard violations from judgement calls. Documented repo standards override the baseline. Skip anything tooling already enforces.

- **Spec sub-agent prompt** includes both diff commands, the commit list, and the fetched spec/issue contents:
  > Report: (a) requirements the spec asked for that are missing or partial; (b) behaviour in the diff that wasn't asked for (scope creep); (c) requirements that look implemented but where the implementation looks wrong. Quote the spec line for each finding.

If no spec exists, skip the Spec sub-agent and note `"no spec available"`.

### 5. Aggregate without merging or reranking

Present the two reports side by side under separate `## Standards` and `## Spec` headings. Do **not** merge or rerank findings across axes.

End with a one-line summary: total findings per axis, and the worst issue *within each axis* (if any) — never pick a single winner across axes.
