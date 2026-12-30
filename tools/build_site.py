"""Build the static website from elections/, runs/, and the method files.

For each election folder (elections/<id>/election.yaml) and each measure in it:
  1. reconcile the accepted runs that match the election's pins
  2. write the public data: site/e/<election>/<code>/data.json
  3. write the "Verify this" bundle: .../bundle.zip (everything needed to rerun)
  4. write the copy-paste prompt: .../prompt.txt
  5. render the measure page, with campaign data (elections/<id>/campaign.yaml) if present
Then the home, election, values, method, and verify pages, one page per person or
organization in the campaign data (their record across all elections), and the
do-it-yourself packs (dist/portable as a zip).

The output folder is plain static files. Any static host can serve it.

Usage: python3 tools/build_site.py [--elections ca-2026-11,...] [--out build/site]
"""
import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_prompt import build as build_prompt  # noqa: E402
from reconcile import reconcile  # noqa: E402
import campaign  # noqa: E402
from quotes import spans as quote_spans, ws  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "site/templates"
STATIC = ROOT / "site/static"
# Cloudflare Workers rejects any published asset of 25 MiB or more.
ASSET_LIMIT = 25 * 1024 * 1024
PART_SIZE = 20 * 1024 * 1024


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def highlight(text, quotes):
    """Wrap each quoted span in <mark>, merging overlaps. Returns safe HTML.
    Matching follows tools/quotes.py, so highlighting works on whitespace-collapsed text."""
    text = ws(text)
    spans = []
    for q, ref in quotes:
        for a, b in (quote_spans(q, text) or []):
            spans.append([a, b, [ref]])
    spans.sort()
    merged = []
    for s in spans:
        if merged and s[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], s[1])
            merged[-1][2] += s[2]
        else:
            merged.append(s)
    out, pos = [], 0
    for a, b, refs in merged:
        out.append(escape(text[pos:a]))
        out.append(Markup(f'<mark data-refs="{escape(" ".join(refs))}">') + escape(text[a:b]) + Markup("</mark>"))
        pos = b
    out.append(escape(text[pos:]))
    return Markup("").join(out)


RESULT_ORDER = {"both": 0, "supports": 1, "conflicts": 2}


def views(rec):
    """Page views over the shown (consensus) concerns: grouped by domain, and by clause.
    Nothing is ranked; within a domain, concerns keep the list's order."""
    shown = [c for c in rec["results"] if c["status"] == "consensus"]
    by_domain = {}
    for c in shown:
        by_domain.setdefault(c["domain"], []).append(c)
    n = max(len(rec["models"]), 1)
    by_clause = {cl["id"]: {"supports": [], "conflicts": []} for cl in rec["clauses"]}
    for c in shown:
        for e in c["evidence"]:
            if e["agree"] * 2 > n and e["clause_id"] in by_clause and c not in by_clause[e["clause_id"]][e["effect"]]:
                by_clause[e["clause_id"]][e["effect"]].append(c)
    counts = {r: sum(c["result"] == r for c in shown) for r in RESULT_ORDER}
    return shown, by_domain, by_clause, counts


def zip_bytes(files):
    """files: {archive name: bytes}. Fixed timestamps so identical inputs give identical zips."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, files[name])
    return buf.getvalue()


def zip_bundle(path, files):
    data = zip_bytes(files)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def publish_bytes(dest, name, data):
    """Write one published file, or numbered parts plus a reassembly note, each under the host limit.

    Returns the filename a page should link and the part names (empty when the file is published whole).
    The original bytes are unchanged: concatenating the parts restores them.
    """
    if len(data) < ASSET_LIMIT:
        (dest / name).write_bytes(data)
        return name, []
    parts = []
    for i in range(0, len(data), PART_SIZE):
        chunk = data[i:i + PART_SIZE]
        if len(chunk) >= ASSET_LIMIT:
            raise SystemExit(f"{name} part is {len(chunk)} bytes; published files must be under {ASSET_LIMIT}")
        part = f"{name}.part{len(parts) + 1}"
        (dest / part).write_bytes(chunk)
        parts.append(part)
    digest = hashlib.sha256(data).hexdigest()
    note = "\n".join([
        f"The complete file {name} is {len(data)} bytes, at or above the 25 MiB publish limit ({ASSET_LIMIT} bytes).",
        f"SHA-256 of the complete file: {digest}",
        "These parts are the original bytes, in order. Concatenate them to restore the file:",
        *[f"  {part}" for part in parts],
        f"cat {' '.join(parts)} > {name}",
        "No content is dropped or rewritten.",
        "",
    ])
    linked = f"{name}.parts.txt"
    (dest / linked).write_text(note)
    restored = b"".join((dest / part).read_bytes() for part in parts)
    if restored != data or hashlib.sha256(restored).hexdigest() != digest:
        raise SystemExit(f"reassembly of {name} did not match the original bytes")
    return linked, parts


def archive_files(archived):
    """Bundle entries for an archived source. Large files are stored as the same byte parts."""
    if not archived:
        return {}
    path = ROOT / archived
    name = Path(archived).name
    data = path.read_bytes()
    if len(data) < ASSET_LIMIT:
        return {f"source/{name}": data}
    entries = {}
    parts = []
    for i in range(0, len(data), PART_SIZE):
        part = f"source/{name}.part{len(parts) + 1}"
        entries[part] = data[i:i + PART_SIZE]
        parts.append(Path(part).name)
    digest = hashlib.sha256(data).hexdigest()
    entries["source/README-reassembly.txt"] = (
        f"The archived file {name} is {len(data)} bytes, at or above the 25 MiB publish limit.\n"
        f"SHA-256 of the complete file: {digest}\n"
        "Concatenate these parts, in order, to restore the original bytes:\n"
        + "\n".join(parts) + "\n"
        f"cat {' '.join(parts)} > {name}\n"
    ).encode()
    return entries


def publish_zip(dest, name, data):
    """Publish a zip, splitting it when the zip itself would be at or above the host limit.

    Returns the linked filename, part names, and the SHA-256 of the complete zip.
    """
    digest = hashlib.sha256(data).hexdigest()
    if len(data) >= ASSET_LIMIT and (dest / name).exists():
        (dest / name).unlink()
    linked, parts = publish_bytes(dest, name, data)
    return linked, parts, digest


def assert_published_sizes(root):
    bad = []
    for path in root.rglob("*"):
        if path.is_file() and path.stat().st_size >= ASSET_LIMIT:
            bad.append(f"{path.relative_to(root)} {path.stat().st_size} bytes")
    if bad:
        raise SystemExit("published files at or above 25 MiB:\n" + "\n".join(bad))


BUNDLE_README = """Only Tradeoffs: verification bundle for {code} ({ballot_label}), {election}

Everything here is what the official run received and returned. campaign.json is the funder data shown on the measure page. It was never sent to a model. To rerun the official evaluation:

  pip install pyyaml jsonschema openai
  export XAI_API_KEY=...   # your own key; official runs use the xAI API
  python3 tools/run_eval.py measure.json --concerns values.yaml --runs 3 --out myruns
  # defaults: --provider openai --model grok-4.7 --base-url https://api.x.ai/v1
  # compare your results (value x result, and clause x value x effect) with reconciled.json

Or paste prompt.txt into any chat and compare the JSON it returns.

Contents
  measure.json          the clauses and current law the model was given
  values.yaml           value list {concern_version}
  prompts/              system prompt, user template, blocked terms ({prompt_version})
  schema.json           output schema
  runs/                 every saved attempt for this measure: manifest, exact prompt file name, raw reply,
                        parsed output, validation errors (rejected attempts included)
  reconciled.json       the published result
  campaign.json         funders, committees, and sources shown on the measure page; never sent to a model
  tools/                the scripts that built the prompts, validated, and reconciled

The model is not fully deterministic and vendors update models, so compare findings, not wording.
"""


def build_measure(election, m_entry, concerns, concerns_path, out_root, env, runs_dir, camp, ents, policy):
    mpath = ROOT / m_entry["file"]
    measure = json.loads(mpath.read_text())
    rec = reconcile(measure, runs_dir, election["pins"], concerns, hashlib.sha256(mpath.read_bytes()).hexdigest())
    code_slug = slug(m_entry["code"])
    out = out_root / "e" / election["id"] / code_slug
    out.mkdir(parents=True, exist_ok=True)
    meta = {k: m_entry.get(k) for k in ("code", "ballot_label", "jurisdiction", "kind", "source", "source_name")}
    src = measure.get("source") or meta.get("source") or {}
    meta["source"] = src
    if src.get("archived"):
        # Publish our archived copy of the official source next to the page, and the import log.
        arch = ROOT / src["archived"]
        out.mkdir(parents=True, exist_ok=True)
        linked, parts = publish_bytes(out, "source" + arch.suffix, arch.read_bytes())
        meta["source_copy"] = linked
        meta["source_parts"] = parts
        meta["source_split"] = bool(parts)
        # A shared source file can have one import log per measure. Use the log
        # named on the measure when it is recorded; otherwise use the sibling log.
        if src.get("import_log"):
            log = arch.parent / src["import_log"]
            if not log.is_file():
                raise SystemExit(f"{measure['measure_id']}: missing import log {log}")
        else:
            log = arch.with_suffix(".import-log.txt")
        if log.is_file():
            meta["source_log"] = "import-log.txt"
            shutil.copyfile(log, out / "import-log.txt")
    rec.update(meta=meta, election_id=election["id"], synthetic=election.get("synthetic", False))

    # copy-paste prompt (seed 1); the prompt depends only on the measure and seed
    tmp = out / ".tmp"
    _, p = build_prompt(mpath, 1, concerns_path, tmp)
    shutil.rmtree(tmp)
    paste = f"{p['messages'][0]['content']}\n\n---\n\n{p['messages'][1]['content']}"
    (out / "prompt.txt").write_text(paste)

    camp_view = campaign.measure_view(m_entry["code"], camp, ents, policy)
    campaign_bundle = {
        "note": "Funder data shown on the measure page. Never sent to a model.",
        "collected": camp_view is not None,
        "campaign": camp_view,
    }
    files = {
        "README.txt": BUNDLE_README.format(code=meta["code"], ballot_label=meta["ballot_label"], election=election["name"],
                                           concern_version=election["pins"]["concern_list_version"],
                                           prompt_version=election["pins"]["prompt_version"]).encode(),
        "measure.json": mpath.read_bytes(),
        **archive_files(meta["source"].get("archived")),
        "values.yaml": Path(concerns_path).read_bytes(),
        "schema.json": (ROOT / f"schema/eval-output-{election['pins']['prompt_version']}.schema.json").read_bytes(),
        "prompt.txt": paste.encode(),
        "reconciled.json": json.dumps(rec, indent=2, ensure_ascii=False).encode(),
        "campaign.json": json.dumps(campaign_bundle, indent=2, ensure_ascii=False).encode(),
    }
    pv = election["pins"]["prompt_version"]
    for f in (f"system-{pv}.md", f"user-{pv}.md", "blocked-terms.txt"):
        files[f"prompts/{f}"] = (ROOT / "prompts" / f).read_bytes()
    for f in ("build_prompt.py", "validate_output.py", "run_eval.py", "reconcile.py", "official.py"):
        files[f"tools/{f}"] = (ROOT / "tools" / f).read_bytes()
    for f in sorted((runs_dir / measure["measure_id"]).rglob("*.json")):
        files[f"runs/{f.relative_to(runs_dir / measure['measure_id'])}"] = f.read_bytes()
    bundle = zip_bytes(files)
    linked, parts, digest = publish_zip(out, "bundle.zip", bundle)
    rec["bundle_sha256"] = digest
    rec["bundle_file"] = linked
    rec["bundle_parts"] = parts
    rec["bundle_split"] = bool(parts)
    (out / "data.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))

    # quotes to highlight: evidence of every shown or disputed concern
    quotes = {}
    for c in rec["results"]:
        if c["status"] in ("consensus", "split"):
            for e in c["evidence"]:
                quotes.setdefault(e["clause_id"], []).append((e["quote"], c["value_id"]))
    clauses = [{"id": c["id"], "anchor": "clause-" + slug(c["id"]),
                "html": highlight(c["text"], quotes.get(c["id"], []))} for c in rec["clauses"]]
    anchors = {c["id"]: c["anchor"] for c in clauses}
    shown, by_domain, by_clause, counts = views(rec)
    page = env.get_template("measure.html").render(
        election=election, m=rec, meta=meta, clauses=clauses, anchors=anchors,
        shown=shown, by_domain=by_domain, by_clause=by_clause, counts=counts,
        n_values=len(concerns["concerns"]),
        restate={k: v[0]["text"] for k, v in rec["restatements"].items() if v},
        analysis_groups=[(cid, [x for x in rec["analysis"] if x["clause_id"] == cid])
                         for cid in dict.fromkeys(x["clause_id"] for x in rec["analysis"])],
        splits=[c for c in rec["results"] if c["status"] == "split"],
        camp=camp_view,
        policy_min=policy.get("individual_min_usd", 0), depth=3)
    (out / "index.html").write_text(page)
    n_runs = max((len(md["seeds"]) for md in rec["models"]), default=0)
    return {**meta, "slug": code_slug, "n_models": len(rec["models"]), "n_runs": n_runs,
            "n_shown": len(shown), "counts": counts}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--elections", default="all")
    ap.add_argument("--out", default=str(ROOT / "build/site"))
    ap.add_argument("--runs", default=str(ROOT / "runs"))
    ap.add_argument("--concerns", default=str(ROOT / "concerns/v1-draft.yaml"))
    a = ap.parse_args()

    out_root = Path(a.out)
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True)
    shutil.copytree(STATIC, out_root / "static")
    concerns = yaml.safe_load(Path(a.concerns).read_text())
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]),
                      trim_blocks=True, lstrip_blocks=True)
    built = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    env.globals.update(built=built, concerns_version=concerns["version"], concerns_frozen=concerns["frozen"],
                       value_by_id={c["id"]: c for c in concerns["concerns"]})
    # depth: how many folders down the page sits, or "/" for a page served at any path (404)
    env.filters["rel"] = lambda depth: depth if isinstance(depth, str) else "../" * depth
    env.filters["host"] = lambda url: re.sub(r"^https?://([^/]+).*", r"\1", url or "")
    env.filters["mname"] = lambda slug: slug.split("__", 1)[-1]          # vertex__gemini-x -> gemini-x
    env.filters["shortq"] = lambda q: q.split("?")[0] + "?" if "?" in q else q  # first sentence only

    ents, policy = campaign.load_entities()
    folders = sorted((ROOT / "elections").glob("*/election.yaml"))
    wanted = None if a.elections == "all" else set(a.elections.split(","))
    elections, camp_list = [], []
    for f in folders:
        e = yaml.safe_load(f.read_text())
        if wanted and e["id"] not in wanted:
            continue
        jur = {j["id"]: j for j in e["jurisdictions"]}
        camp = campaign.load_campaign(e["id"])
        errs, _ = campaign.check(e, camp, ents)
        if errs:
            sys.exit(f"{e['id']}: campaign data has errors; run `python3 tools/campaign.py check {e['id']}`")
        measures = [build_measure(e, m, concerns, a.concerns, out_root, env, Path(a.runs), camp, ents, policy)
                    for m in e["measures"]]
        camp_list.append((e, camp, {m["code"]: m for m in measures}))
        groups = [{"j": j, "measures": [m for m in measures if m["jurisdiction"] == j["id"]]} for j in e["jurisdictions"]]
        (out_root / "e" / e["id"] / "index.html").write_text(
            env.get_template("election.html").render(election=e, groups=groups, jur=jur, depth=2))
        elections.append({**e, "n_measures": len(measures)})
        print(f"{e['id']}: {len(measures)} measures")

    elections.sort(key=lambda e: e["date"], reverse=True)
    domains = {}
    for c in concerns["concerns"]:
        domains.setdefault(c["domain"], []).append(c)
    pages = {
        "index.html": ("index.html", {"elections": elections, "depth": 0}),
        "values/index.html": ("values.html", {"domains": domains, "questions": concerns["questions"], "flags": concerns["flags"], "depth": 1}),
        "method/index.html": ("method.html", {"depth": 1}),
        "verify/index.html": ("verify.html", {"depth": 1}),
        "404.html": ("404.html", {"depth": "/"}),
    }
    records = campaign.entity_records(camp_list, ents, policy)
    people = []
    for eid, rows in records.items():
        totals = {s: sum(r["amount_usd"] or 0 for r in rows if r["role"] == "contributor" and r["side"] == s) for s in campaign.SIDES}
        people.append({**ents[eid], "rows": rows, "totals": totals,
                       "n_measures": len({(r["election"]["id"], r["measure"]["code"]) for r in rows})})
        pages[f"p/{eid}/index.html"] = ("entity.html", {"ent": ents[eid], "rows": rows, "totals": totals, "depth": 2})
    people.sort(key=lambda p: (p["kind"] == "committee", p["name"].lower()))
    pages["p/index.html"] = ("people.html", {"people": people, "policy": policy, "depth": 1})
    for path, (tpl, ctx) in pages.items():
        (out_root / path).parent.mkdir(parents=True, exist_ok=True)
        (out_root / path).write_text(env.get_template(tpl).render(**ctx))

    portable = ROOT / "dist/portable"
    if portable.exists():
        files = {str(p.relative_to(portable)): p.read_bytes() for p in portable.rglob("*") if p.is_file()}
        packs = zip_bytes(files)
        linked, _, _ = publish_zip(out_root / "verify", "only-tradeoffs-packs.zip", packs)
        if linked != "only-tradeoffs-packs.zip":
            print(f"verify packs published as {linked} because the zip is at or above 25 MiB")
    assert_published_sizes(out_root)
    print(f"site → {out_root} ({sum(1 for _ in out_root.rglob('*.html'))} pages)")


if __name__ == "__main__":
    main()
