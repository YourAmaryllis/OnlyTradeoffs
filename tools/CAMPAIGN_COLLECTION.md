# Collecting campaign-finance records

Campaign data is collected separately from the text evaluation. Models never receive funders, committees, contributions, or endorsements. The evaluation prompts still say so.

## What to collect

For each statewide measure, from the official state or local filing office:

- committees formed to support or oppose the measure
- contributions to those committees
- amounts, as filed
- the source URL and the date the filing was fetched
- the as-of date printed by the filing office, when it gives one

Store committees, contributions, and endorsements in `elections/<id>/campaign.yaml`. Store each person, organization, and committee once in `data/entities.yaml`. The schema is the one `tools/campaign.py` checks.

## Rules

- Use official state or local filing sources. Do not invent donors, sides, or amounts.
- Do not take amounts from news stories, Ballotpedia, or other unofficial summaries.
- Keep the name as it appears on the filing.
- If a committee's filing covers more than one measure and does not allocate the money, list the committee on each measure it names and do not copy the unallocated gifts onto every measure.
- If no usable public filing can be retrieved, say so in that election's `campaign.yaml` sources and leave the measure without fabricated rows.
- A measure that was checked and has no committee on record is listed with empty committee and contribution lists. A measure that has not been checked is left out of `measures`.
- Individuals below `individual_min_usd` in `data/entities.yaml` may be stored, but the page counts them without naming them.
- Run `python3 tools/campaign.py check <election-id>` before building.

## What not to do

Do not add campaign records to measure text, prompts, or model runs. The downloadable bundle includes the funder data shown on the page, marked as never sent to a model.
