<p align="center"><img src="assets/pinfactor.svg" width="96" alt="PinFactor logo"></p>

# PinFactor: Connector Manufacturer Price Factor Agent

*Connector Price Intelligence*

An agent that compares connector prices across manufacturers using **Digi-Key data**. It does not stop at pin count. It matches parts on every characteristic available and prices them at the quantity break closest to your target. It then reports how much more or less each manufacturer costs than a baseline, with the evidence behind every number.

> Example question: *"For sealed, unsealed, FPC, wire-to-wire, wire-to-board and board-to-board connectors at 2–5 positions, how do Molex, Hirschmann and Lear prices compare with TE Connectivity at 2,500 units?"*

## What it produces

| Output | Contents |
|---|---|
| **Manufacturer summary** | Mean factor, median, range, pin counts included and excluded, and an exploratory trend when the data supports one |
| **Spec match & pricing** | Baseline part, comparison part, match %, confidence, differences and unknowns, selected break, both prices, factor, flags |
| **Evidence per pair** | Field-by-field comparison with both values, status and source, all price breaks, why each part was chosen, close alternatives |
| **Agent trace** | Every search, filter, rejection and selection decision, with timestamps |
| **Exports** | Excel workbook (all of the above plus every listed price break), Markdown report, full JSON |

## How it decides

1. **Find.** It searches each manufacturer's parts for every category and pin count, keeps only active parts with the right position count and category, and logs everything it drops along with the reason.
2. **Match.** It compares 30+ characteristics in three tiers:
   - **Must-match.** Any conflict rejects the pair: positions, rows, application (W2W / W2B / B2B / FPC), connector type, contact gender, mounting, orientation, termination, pitch, row spacing, FPC contact side and cable thickness, and B2B stacking height.
   - **Important.** Matched whenever listed: sealing, IP rating, locking, keying, populated positions, wire gauge, current, voltage, temperature, UV, and others.
   - **Secondary.** May differ with a disclosed note: materials, finish, flammability, colour, and any other parameter listed for both parts.
3. **Score.** Weighted match % (must ×3, important ×2, secondary ×1).
   - **Unknown is never a match.** It lowers the score and the confidence.
   - Inferred values, such as "vertical" when no right-angle designation is listed, are labelled and scored below stated values.
   - Confidence is **High**, **Medium** or **Low**. Rejected pairs are never used.
4. **Select.** It takes the highest-confidence pair for each manufacturer and pin count.
   - Ranking goes by confidence, then score, then price availability, then fewer unknowns. Price level is never a ranking input, so selection cannot bias the factor.
   - Close alternatives are listed.
   - The baseline anchor is the baseline part that gives the best comparable coverage across manufacturers.
5. **Price.** It uses the listed break closest to the target quantity (default 2,500).
   - 2,000 and 4,000 breaks → 2,000. Only 10,000 → 10,000.
   - A tie uses the lower quantity and is flagged.
   - Digi-Reel is ignored because of its reeling fee.
   - If no usable price is listed, the result is **Price unavailable**. Prices are never estimated, and currencies are never mixed.
6. **Factor.** `comparison unit price ÷ baseline unit price` for each pin count.
   - Averages include only valid factors at or above the chosen minimum confidence.
   - Missing comparisons are excluded, never counted as zero.
   - A linear trend against pin count is shown only with ≥ 4 points, and is labelled exploratory.

## Advanced workspaces

The app has six workspaces. **Factor analysis** is the core comparison described above. The other five build on
the same matching rules and Digi-Key data, and never estimate a missing price.

| Workspace | What it answers |
|---|---|
| **BOM analysis** | Upload a parts list (CSV or Excel). Each line is found on Digi-Key and given its category and pin count. The agent finds the best must-match equivalent per manufacturer, prices both at the line quantity and totals the savings. Only Medium-or-better matches count. |
| **Cost intelligence: full connection cost** | Prices the whole connection, not just the housing: housing, one terminal per position, wire seals (sealed) and the mating half. Terminals come from Digi-Key associated products or the same product family. Board-mount, IDC and FPC parts have contacts built in. Plating and wire range are compared like-for-like. |
| **Cost intelligence: volume curve** | The factor at 1 to 50,000 units, using the price tier a buyer actually pays at each quantity, plus the quantity where the cheaper supplier changes. |
| **Cost intelligence: supply risk** | A 0–100 score per part from four inputs: lifecycle, stock against the quantity needed, lead time, and how many manufacturers offer an equivalent. It is shown next to every factor (for example "0.69 · High risk"). |
| **Cost intelligence: Price DNA and fair price** | An explainable model fitted on every priced part shows what drives price (for example "Sealed +261%"), with bootstrap intervals. It also gives each part's fair price and flags parts priced beyond the model's typical error. |
| **Supplier negotiation** | Target prices backed by evidence, the savings at the target quantity and leverage strength, plus a supplier brief ready to paste into an e-mail. |
| **Monitoring and alerts** | Dated price records compared with the current run. Alerts cover price moves of 5% or more, stock drops, lifecycle changes and factor shifts. `.github/workflows/weekly-price-history.yml` records live prices every Monday once the repository secrets `DIGIKEY_CLIENT_ID` and `DIGIKEY_CLIENT_SECRET` are set. |
| **Review and certificates** | Engineers approve or reject each pair, and each decision is saved to an audit trail you can export or import. The matcher learns which characteristics decide approval and shows a learned score beside the standard one. The standard rules never change. Each pair also gets a one-page PDF replacement certificate. |

Component data for the full connection cost is cached in `data/demo/connection_kits.json`. To refresh it from the API, run `python scripts/build_connection_kits.py`.

## Run it

**Demo (no keys needed):** the app opens on a **recorded Digi-Key snapshot**: 1,763 real connector listings with their prices and retrieval dates, captured from the live API. Replaying it gives exactly the same results as the live run that recorded it (verified for all 72 comparisons). A **synthetic** catalog (`SYN-…` parts, invented prices) is also included to show edge cases such as ties, missing prices and rejections.

```bash
pip install -r requirements.txt
streamlit run app.py          # web UI
python cli.py --demo          # command line
python -m pytest              # 83 rule, end-to-end, security, live-data and datasheet tests
```

**Live Digi-Key data:**

1. Create a **Production** app at [developer.digikey.com](https://developer.digikey.com) (Organization → Production Apps) and subscribe it to **Product Information V4**.
2. Copy `.env.example` to `.env` and fill in `DIGIKEY_CLIENT_ID` and `DIGIKEY_CLIENT_SECRET`. On Replit, add them under **Secrets** instead.
3. Choose **Live Digi-Key API** in the sidebar, or run:

```bash
python cli.py --live --out reports/
python cli.py --live --record-snapshot data/demo/live_snapshot.json   # save a dated snapshot for demos
```

Responses are cached for 24 hours in `data/cache/` to stay within Digi-Key rate limits. Every price keeps its retrieval timestamp. When `data/demo/live_snapshot.json` exists, the UI also offers it as a source, so others can replay real data without keys.

**Replit:** import this GitHub repository into Replit and press **Run**. The `.replit` file installs the dependencies and starts Streamlit.

## Security and robustness

- **Secrets.** Keys come only from `.env` or Replit Secrets and are never logged. The client `repr` hides them, and error messages never echo server responses to the token request.
- **Quota protection.** Each run is capped at `MAX_API_CALLS_PER_RUN` calls (default 300). When the server's own keys are used, all visitors together are capped at `MAX_API_CALLS_PER_DAY` calls per UTC day (default 800). A run that hits a cap keeps its results so far and marks the rest as *Not run*.
- **Failure isolation.** Network errors, 5xx and 429 responses are retried with backoff. A category and pin-count combination that still fails is marked *Data retrieval failed*, and the run continues. Authentication failures stop the run with a clear message.
- **Output safety.**
  - Excel exports cannot contain formulas, which prevents formula injection.
  - Links are limited to `http(s)`.
  - Listing text is Markdown-escaped in the UI and in reports.
  - Visitors see generic error messages instead of tracebacks.
- **Input hygiene.** Duplicate comparison names are dropped. A manufacturer that resolves to the baseline's Digi-Key entries is never compared with itself.

## Project layout

```
app.py                     Streamlit UI
cli.py                     Command-line runner
connector_agent/
  agent.py                 Orchestration: search → filter → anchor → match → price → factor → summary
  matching.py              Field tiers, comparators, scoring, confidence
  normalize.py             Digi-Key v4 record → normalized part with per-field sources
  pricing.py               Price-break selection rules
  stats.py                 Mean / median / range and exploratory trend
  digikey.py               OAuth2 client with retry, rate-limit handling and caching
  sources.py               Live API, recorded snapshot and synthetic catalog sources
  categories.py            Category definitions and membership rules
  report.py                Tables and Excel / Markdown / JSON exports
scripts/make_synthetic_catalog.py   Builds the synthetic demo catalog
tests/                     Rule tests and end-to-end agent tests
```

## Calibration against live Digi-Key data

The matching rules were tuned on a live run of all six categories, pins 2–5, TE Connectivity against Molex, Hirschmann and Lear. That run surfaced several differences from Digi-Key's documented format, all now handled and covered by tests:

- `Style` values such as "Cable/Wire to Cable/Wire" and "Board to Board or Cable", which can mean more than one application.
- Contact types "Non-Gendered", "Male or Female" and "Forked".
- IP ratings listed under *Features* rather than under *Ingress Protection*.
- FPC cable-thickness ranges.
- "Positions Loaded: All".
- Marketplace (non-authorized) price variations, which are excluded.
- Accessories, D-Sub, circular connectors and FFC jumpers returned by keyword search, which are filtered out.
- Brand entries such as "AirBorn, a Molex company", which are not counted as Molex.

Further rules that came out of the run:

- **Cable-side housings.** Digi-Key lists no style for these. They are recorded as *wire-to-wire / wire-to-board (inferred)*, and the inference is shown and scored below stated values.
- **Sealing.** A sealed-vs-unsealed pair is capped at Low confidence, so it never reaches the averages.
- **Distant price breaks.** A selected break more than 2× away from the target quantity is flagged.

## Scope and limitations

- **Specification sources.** Characteristics come from three sources, and each value records which one it came from:
  1. **Digi-Key listing.** The parametric listing data.
  2. **Manufacturer datasheet.**
     - For each selected pair, the agent downloads the linked PDF and extracts current, voltage, temperature, wire gauge, IP and UV ratings, cited as *Datasheet p.N*.
     - Extraction is rule-based, needs no AI service, and has no cost.
     - It only fills values the listing leaves Unknown and never overwrites a listed value.
     - Each part shows a datasheet status: read, web page rather than PDF, scanned image, or blocked by the manufacturer's site.
     - Many linked documents are mechanical drawings without ratings, so the agent leaves those values Unknown rather than guessing.
  3. **Engineer-verified overrides.** Values entered in `data/spec_overrides.csv` (manufacturer, mpn, field, value, source), for example from a product specification document.
- **Mating style.** Reported for every part, derived from the listed connector type, mounting and locking (for example *"Receptacle, Free Hanging (In-Line), latch"*, or *"FPC/FFC insertion, bottom, flip lock"*). It is shown for review but not scored separately, because the characteristics it is built from are already scored.
- **Coverage.** Results depend on what Digi-Key stocks. In the live run, Lear was not listed on Digi-Key, and Hirschmann was listed only for circular and sensor products, with no rectangular or FPC connectors. The agent then reports *"Manufacturer not found on Digi-Key"* or *"No comparable part"* instead of forcing a match.
- **Overlapping categories.** Sealed and unsealed describe construction, while wire-to-board and the other categories describe application, so a part can appear in two of them. Each category is still analysed separately.
- **Demo data.** The synthetic catalog is for demonstrating behaviour only. Use live data or a recorded snapshot for pricing decisions.
