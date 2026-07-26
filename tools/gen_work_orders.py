#!/usr/bin/env python3
"""Generate self-contained cbtdag work orders from a dag.json.

Deterministic assembly, not authorship: every field is copied out of the DAG so
work orders can be regenerated at zero token cost whenever the DAG or the
template changes. Contract hashes are imported from cbtdag-cli so the values
written here match what `archive-lookup` will search for.

  python3 tools/gen_work_orders.py design/fleet-integration-cycle-dag.json

Waves are derived the same way the executor derives them: an edge blocks only if
its contract is `internal` (provisional, sequences tasks inside a chunk) or the
consumer sits in a chunk whose readiness_gate is sequential_ready. Frozen
boundary contracts never block -- that is the whole point of freezing them.
"""

from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import re
import sys
from pathlib import Path

CLI_PATH = Path.home() / ".claude/skills/cbtdag/references/cbtdag-cli.py"


def load_hasher():
    """Import compute_contract_hash from cbtdag-cli (hyphenated filename)."""
    spec = importlib.util.spec_from_file_location("cbtdag_cli", CLI_PATH)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {CLI_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cbtdag_cli"] = mod
    spec.loader.exec_module(mod)
    return mod.compute_contract_hash


def compute_waves(dag: dict, chunk_of: dict[str, str]) -> dict[str, int]:
    tasks = {t["id"] for t in dag["tasks"]}
    contracts = {c["id"]: c for c in dag["contracts"]}
    seq_chunks = {
        c["id"]
        for c in dag["chunks"]
        if "sequential_ready" in str(c.get("readiness_gate", ""))
    }
    blockers: dict[str, set[str]] = collections.defaultdict(set)
    for e in dag["edges"]:
        c = contracts.get(e["contract_id"])
        internal = c is not None and c.get("scope") == "internal"
        if internal or chunk_of.get(e["to"]) in seq_chunks:
            blockers[e["to"]].add(e["from"])

    wave: dict[str, int] = {}
    done: set[str] = set()
    n = 0
    while len(done) < len(tasks):
        n += 1
        layer = [t for t in tasks if t not in done and blockers[t] <= done]
        if not layer:
            raise SystemExit(f"cycle among: {sorted(tasks - done)}")
        for t in layer:
            wave[t] = n
        done |= set(layer)
    return wave


def bullets(items, empty: str = "none") -> str:
    items = [i for i in (items or []) if str(i).strip()]
    if not items:
        return empty
    return "\n".join(f"- {i}" for i in items)


def render_signature(contract: dict) -> str:
    sig = contract.get("type_signature")
    if sig is None:
        return "(not specified)"
    if isinstance(sig, str):
        return sig
    return "\n".join(f"{k}: {v}" for k, v in sig.items())


def render_fixtures(contract: dict) -> str:
    fx = contract.get("fixtures") or []
    if not fx:
        return (
            "_No fixtures on this contract (internal/provisional). Derive your own "
            "cases from the invariants above and the acceptance criteria._"
        )
    out = []
    for f in fx:
        if isinstance(f, str):
            out.append(f"- {f}")
            continue
        label = f.get("label") or f.get("name") or "fixture"
        given = f.get("input", f.get("given", ""))
        out.append(f"- **{label}**")
        out.append(f"  - given: `{given}`")
        # Exactly one of these is present per fixture; an error fixture whose
        # expectation silently rendered blank would delete half the verification
        # floor, so assert we recognised the shape rather than emitting nothing.
        if "expected_output" in f:
            out.append(f"  - expect: `{f['expected_output']}`")
        elif "expected_error" in f:
            out.append(f"  - expect **error**: `{f['expected_error']}`")
        elif "expected" in f:
            out.append(f"  - expect: `{f['expected']}`")
        else:
            raise SystemExit(
                f"fixture {label!r} has no recognised expectation key: {sorted(f)}"
            )
        if f.get("notes"):
            out.append(f"  - note: {f['notes']}")
    return "\n".join(out)


def render_contract(contract: dict, hasher, role: str, task_of_role: str) -> str:
    lines = [f"### `{contract['id']}`"]
    if contract.get("name"):
        lines.append(f"**Name**: {contract['name']}")
    lines += [
        f"**Type**: {contract.get('type', 'interface')}",
        f"**Scope**: {contract.get('scope', '?')} | "
        f"**Maturity**: {contract.get('maturity', '?')}",
    ]
    if role == "requires":
        lines.append(f"**Provider**: `{task_of_role}`")
        lines.append(
            "**Status**: interface frozen -- build against the signature below. "
            "No executable stub exists (mode is `validated`, not `enforced`); the "
            "provider is being built in parallel."
            if contract.get("maturity") == "frozen"
            else "**Status**: provisional, provider is upstream inside your own chunk "
            "-- its real implementation should exist before you start."
        )
    else:
        lines.append(f"**Consumer**: `{task_of_role}`")
        lines.append(f"**Contract hash**: `{hasher(contract)}`")
        lines.append(
            f"**Verification**: {contract.get('verification_strategy', 'unspecified')}"
        )
    lines += [
        "",
        "**Signature**:",
        "```",
        render_signature(contract),
        "```",
        "",
        "**Invariants**:",
        bullets(contract.get("invariants")),
    ]
    if role == "provides":
        lines += [
            "",
            "**Side Effects**:",
            bullets(contract.get("side_effects")),
            "",
            "**Fixtures**:",
            render_fixtures(contract),
        ]
    if contract.get("notes"):
        lines += ["", f"**Notes**: {contract['notes']}"]
    return "\n".join(lines)


def build_work_order(task, dag, chunk_of, chunks, wave, hasher, repo_root) -> str:
    tid = task["id"]
    cid = chunk_of.get(tid, "?")
    chunk = chunks.get(cid, {})
    contracts = dag["contracts"]

    provides = [c for c in contracts if c.get("from") == tid]
    requires = [c for c in contracts if c.get("to") == tid]

    conventions = [
        c
        for c in dag["metadata"].get("conventions", [])
        if "*" in c.get("applies_to", []) or cid in c.get("applies_to", [])
    ]

    out_artifacts = task.get("output_artifacts") or task.get("outputs") or []
    existing = [
        a for a in out_artifacts if isinstance(a, str) and (repo_root / a).exists()
    ]

    eff = task.get("estimated_effort") or {}
    crit = tid in dag["metadata"].get("critical_path_task_ids", [])

    L: list[str] = [
        f"# Work Order: `{tid}`",
        "",
        "> Generated from "
        f"`{dag['epic']['id']}` dag.json (spec commit "
        f"`{dag['metadata'].get('spec_commit', '?')}`). This file is the complete "
        "brief. You do not need the DAG, the design spec, or any other task.",
        "",
        "## Task",
        f"**ID**: `{tid}`",
        f"**Name**: {task.get('name', '')}",
        f"**Wave**: {wave[tid]}"
        + (" | **on the critical path**" if crit else "")
        + (f" | **Size**: {eff.get('relative_size', '?')}" if eff else ""),
        "",
        task.get("description", ""),
    ]
    if eff.get("notes"):
        L += ["", f"**Scope note**: {eff['notes']}"]

    L += [
        "",
        "## Acceptance Criteria",
        bullets(task.get("acceptance_criteria"), "(none specified)"),
        "",
        "## Mode",
        f"`{dag['epic'].get('mode', 'validated')}` -- contracts are statically "
        "validated, not stub-enforced. Nobody generates a stub for you: implement "
        "against the signatures below, and expect integration verification (not a "
        "stub harness) to catch a boundary mismatch. Honor the signatures exactly.",
        "",
        "## Inputs",
        bullets(task.get("inputs")),
        "",
        "## Expected Outputs",
        bullets(task.get("outputs")),
    ]
    if task.get("output_artifacts"):
        L += ["", "**Artifacts you own (write only these)**:",
              bullets(task["output_artifacts"])]

    L += ["", "## Provides Contracts",
          "These are what your work must satisfy. Downstream tasks are being built "
          "in parallel against exactly these signatures."]
    L += [""] + ([("\n\n".join(
        render_contract(c, hasher, "provides", c.get("to", "?")) for c in provides))]
        if provides else ["_This task provides no outgoing contracts (terminal task)._"])

    L += ["", "## Requires Contracts",
          "Interfaces you consume. Do not redesign them; do not implement them."]
    L += [""] + ([("\n\n".join(
        render_contract(c, hasher, "requires", c.get("from", "?")) for c in requires))]
        if requires else ["_This task has no upstream dependencies._"])

    L += ["", "## Semantic Conventions",
          "Authoritative interpretations for this project. Do not guess or "
          "substitute your own -- a component can be individually correct and still "
          "be mutually anti-symmetric with its neighbours if it invents a convention."]
    if conventions:
        L.append("")
        for c in conventions:
            L.append(f"- **{c['id']}**: {c['statement']}")
    else:
        L += ["", "No project-wide conventions apply to this task. That absence is "
              "deliberate, not an omission."]

    L += [
        "",
        "## Testing Requirements",
        "Tests are part of this task, not a follow-up. The task is not done until "
        "its tests pass.",
        "",
        "- Include every fixture above in the test suite -- they are the floor, not "
        "the ceiling.",
        "- Beyond fixtures, write unit tests for internal correctness: state "
        "transitions, side effects, and semantic alignment with the conventions.",
        "- Prefer tests that set up a realistic condition with exactly one provably "
        "correct outcome, so any deviation registers as a failure. Avoid tests that "
        "check only whether one specific thing went wrong one specific way.",
        "- Run the suite with `python3 -m pytest` (the checked-in `.venv` has no "
        "pytest installed).",
        "- `pisces` is an OPTIONAL dependency, installed editable from a sibling "
        "checkout at `../pisces`. Its git checkout state is therefore runtime state: "
        "a stale sibling produces ImportErrors that read like code bugs. If an "
        "optional-dependency import fails, verify the dependency's checkout is "
        "current (`git fetch && git status`) before concluding the calling code is "
        "wrong.",
    ]

    if existing:
        L += [
            "",
            "## Write Safety",
            "You are modifying files that already exist and have working tests "
            "against them:",
            bullets(existing),
            "",
            "- Write to a temp path, then rename over the original, then clean up. "
            "An interrupted write must never leave the original truncated.",
            "- If write+swap fits in one tool call in your environment, always do it "
            "that way. If it needs separate calls, weigh the doubled token cost "
            "against your remaining budget.",
            "- Do not reformat, reorder, or 'tidy' code you were not asked to "
            "change: another worker may be editing an adjacent region this wave.",
            "- **Touch only the artifacts listed above.** Other tasks in this wave "
            "own other files in this repo.",
        ]

    L += [
        "",
        "## Chunk Context",
        f"**Chunk**: `{cid}` -- {chunk.get('name', '')}",
        f"**Readiness gate**: {chunk.get('readiness_gate', '?')}",
        "",
        "**Boundary contracts this chunk exposes to the rest of the build**:",
        bullets(chunk.get("boundary_contracts")),
        "",
        "A chunk-internal failure stays inside the chunk. A boundary-contract "
        "failure propagates to every consumer, so boundary signatures are the part "
        "to be most literal about.",
        "",
        "## Reporting",
        "When finished, write your completion report to "
        f"`.cbtdag/work-orders/{tid}.result.md` containing:",
        "",
        "- `STATUS: done` or `STATUS: stuck`",
        "- What you built, file by file",
        "- Test results (the actual pytest summary line)",
        "- Anything in the contract that was ambiguous, contradictory, or "
        "unimplementable as written. This is high-value signal -- a contract fault "
        "is more likely than a worker fault, and saying so is not a failure report.",
        "",
        "If you get stuck, say so early with the specific blocker. Do not invent an "
        "API to get unstuck: if a dependency does not expose what you need, report "
        "that instead. A reported blocker costs one message; a fabricated API that "
        "type-checks and passes its own tests can cost an entire subsystem.",
        "",
    ]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dag", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=None,
                    help="work order dir (default: {dag_dir}/.cbtdag/work-orders)")
    args = ap.parse_args()

    dag = json.loads(args.dag.read_text())
    repo_root = Path.cwd()
    out_dir = args.out or (args.dag.parent / ".cbtdag" / "work-orders")
    out_dir.mkdir(parents=True, exist_ok=True)

    chunks = {c["id"]: c for c in dag["chunks"]}
    chunk_of = {tid: c["id"] for c in dag["chunks"] for tid in c["task_ids"]}
    wave = compute_waves(dag, chunk_of)
    hasher = load_hasher()

    written = []
    for task in dag["tasks"]:
        body = build_work_order(
            task, dag, chunk_of, chunks, wave, hasher, repo_root
        )
        path = out_dir / f"{task['id']}.md"
        path.write_text(body)
        written.append((wave[task["id"]], task["id"], len(body)))

    for w, tid, n in sorted(written):
        print(f"W{w}  {n:>6}B  {tid}")
    print(f"\n{len(written)} work orders -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
