# Only Tradeoffs

Evaluates the official text of US ballot measures clause by clause against a fixed, label-free list of concerns, and shows for every concern whether the text supports it, conflicts with it, or both, with the exact words. It also shows who funds, supports, and opposes each measure, kept apart from the text analysis. Those funders come from official campaign-finance filings, collected separately from the model evaluation. The official model never receives them. How to collect them is in `tools/CAMPAIGN_COLLECTION.md`. No verdicts, no scores, no recommendations. Official evaluation is an offline batch on one pinned Grok model (`grok-4.7`) through the xAI API, three seeds. The public site is static and never calls a model. Everything needed to rerun an evaluation is published.

Start with `DESIGN.md`.

## Layout

| Path | What it is |
|---|---|
| `DESIGN.md` | Mission, rules, method, pipeline, website, next steps |
| `research/` | Phase 0: sources, per-perspective concerns (labeled, audit only), the label-free concern list, bias review and response, coverage audit |
| `concerns/v1-draft.yaml` | **Generated** from `research/concerns-v1.md`. What the official model receives. No perspective labels |
| `prompts/` | System prompt, user template, blocked terms, chat workflow for the do-it-yourself packs |
| `schema/` | JSON schema every model output must match |
| `tests/fixtures/` | Synthetic measure with a valid output and a defective one |
| `tests/bias/` | Mirror and swap pairs (`pairs.yaml`), expanded measures, generated report |
| `runs/` | Every model attempt, with its prompt, manifest, raw reply, and validation result |
| `dist/portable/` | **Generated.** Claude skill, Gemini Gem, custom GPT, and a paste prompt for any chat |
| `tools/` | Scripts below |

## Commands

```
python3 tools/coverage_audit.py research           # research/coverage-audit.md
python3 tools/build_concerns.py                     # concerns/v1-draft.yaml
python3 tools/build_prompt.py <measure.json> --seed 1 [--paste]
python3 tools/validate_output.py <measure.json> <output.json>
python3 tools/run_eval.py <measure.json>            # official default: xAI API, grok-4.7, 3 seeds
python3 tools/pipeline.py run <election-id>         # same official target, every measure
python3 tools/run_eval.py <measure.json> --provider grokbuild --model grok-4.7 --reply reply.json
# grokbuild reads a JSON file a Grok Build worker already wrote. It does not call an API.
python3 tools/run_batch.py <measures...> --jobs 6
python3 tools/bias_check.py expand | compare
python3 tools/build_portable.py                     # dist/portable/
python3 tools/build_site.py                         # build/site from saved runs
```

Python 3 with `pyyaml`, `jsonschema`, and `jinja2` to build the site. Official runs also need `openai` and `XAI_API_KEY`. The do-it-yourself packs can still be pasted into Claude, Gemini, ChatGPT, or another chat; those chats are self-checks, not the official evaluation.

## Requirements for importing scanned filings

- `brew install tesseract poppler` (Tesseract 5, `pdftoppm`)
- `pip install pdfplumber rapidocr_onnxruntime`
- `python3 tools/import_measure.py --pdf ... --ocr vote` (default) reads each page three ways and votes; see `tools/ocr_vote.py`.
