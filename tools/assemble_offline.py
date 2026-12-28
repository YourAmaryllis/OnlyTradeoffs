"""Turn a Grok Build worker's findings into a full eval-output JSON file.

The worker lists only the clauses it was asked to cover, and only the values
those clauses move. This fills every other value with result `none`, adds the
mirror evidence the prompt requires (same clause, same quote, opposite effect),
and recomputes each result from its evidence. It then runs the same validator
as an official run.

Findings JSON:
  {"measure_id", "restatements": [{"clause_id", "text"}],
   "evidence": [{"value_id", "clause_id", "quote", "effect", "why", "certainty"}],
   "analysis": [{"clause_id", "question_id", "answer", "disputed"}],
   "flags": [{"clause_id", "flag_id", "quote", "note"}]}

Usage:
  python3 tools/assemble_offline.py <measure.json> <findings.json> --out <output.json> [--part-clauses "id1,id2"]
Exit 0 only when the assembled output is valid.
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_output import OPPOSITE, result_of, validate  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def assemble(measure, clist, findings, part=None):
    """Return (output, problems). problems are assembler problems; schema problems come from validate."""
    problems = []
    by_id = {c["id"]: c for c in clist["concerns"]}
    allowed = None if part is None else set(part)
    ev = defaultdict(list)
    seen = defaultdict(set)

    for item in findings.get("evidence") or []:
        cid = item.get("value_id")
        if cid not in by_id:
            problems.append(f"unknown value {cid}")
            continue
        if item.get("effect") not in ("supports", "conflicts"):
            problems.append(f"{cid}: effect must be supports or conflicts")
            continue
        clause = item.get("clause_id")
        if allowed is not None and clause not in allowed:
            problems.append(f"{cid}: clause outside this part {clause}")
            continue
        key = (clause, item.get("quote"), item.get("effect"))
        if key in seen[cid]:
            continue
        seen[cid].add(key)
        ev[cid].append({
            "clause_id": clause,
            "quote": item.get("quote") or "",
            "effect": item["effect"],
            "why": item.get("why") or "",
            "certainty": item.get("certainty"),
        })

    # Mirror rule: same clause and quote, opposite effect. Copy the mechanism
    # sentence. If the worker already recorded that pair, keep the worker's why.
    for cid, items in list(ev.items()):
        mirror = by_id[cid].get("mirror")
        if not mirror or mirror not in by_id:
            continue
        for e in items:
            pair = [g for g in ev[mirror] if g["clause_id"] == e["clause_id"] and g["quote"] == e["quote"]]
            if any(g["effect"] == OPPOSITE[e["effect"]] for g in pair):
                continue
            if any(g["effect"] == e["effect"] for g in pair):
                problems.append(
                    f"{cid} and mirror {mirror} both use effect {e['effect']} on the same quote in {e['clause_id']}"
                )
                continue
            ev[mirror].append({**e, "effect": OPPOSITE[e["effect"]]})

    values = []
    for c in clist["concerns"]:
        items = ev.get(c["id"], [])
        values.append({"value_id": c["id"], "result": result_of(x["effect"] for x in items), "evidence": items})

    want = {c["id"] for c in measure["clauses"]} if allowed is None else set(allowed)
    restatements, seen_r = [], set()
    for r in findings.get("restatements") or []:
        cid = r.get("clause_id")
        if cid in seen_r:
            continue
        seen_r.add(cid)
        restatements.append({"clause_id": cid, "text": r.get("text") or ""})
    missing = want - seen_r
    if missing:
        problems.append("restatements missing for: " + ", ".join(sorted(missing)))

    out = {
        "measure_id": findings.get("measure_id") or measure["measure_id"],
        "restatements": restatements,
        "values": values,
        "analysis": list(findings.get("analysis") or []),
        "flags": list(findings.get("flags") or []),
    }
    return out, problems


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("measure")
    ap.add_argument("findings")
    ap.add_argument("--out", required=True)
    ap.add_argument("--concerns", default=str(ROOT / "concerns/v1-draft.yaml"))
    ap.add_argument("--part-clauses", default="", help="comma-separated clause IDs this reply is limited to")
    a = ap.parse_args()
    measure = json.loads(Path(a.measure).read_text())
    findings = json.loads(Path(a.findings).read_text())
    clist = yaml.safe_load(Path(a.concerns).read_text())
    part = [s.strip() for s in a.part_clauses.split(",") if s.strip()] or None
    out, problems = assemble(measure, clist, findings, part)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=2, ensure_ascii=False))
    errs = problems + validate(measure, out, clist, part)
    touched = sum(1 for v in out["values"] if v["evidence"])
    print(f"values with evidence: {touched}; evidence rows: {sum(len(v['evidence']) for v in out['values'])}; "
          f"restatements: {len(out['restatements'])}; analysis: {len(out['analysis'])}; flags: {len(out['flags'])}")
    for e in errs:
        print("REJECT", e)
    print("VALID" if not errs else f"{len(errs)} problem(s)")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
