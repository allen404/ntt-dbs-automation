# AGENTS.md: instructions for any AI agent working on NGAGE

Read this whole file first, then `docs/HANDOFF-LOG.md` (newest entry at the
top). Together they are the source of truth for where the work stands.

## Standing rule: keep the handoff log current

Anyone (human or agent) who works in this folder **must record what they are
doing in `docs/HANDOFF-LOG.md` as they go**, not only at the end, so that the
next agent can resume mid-task if the session stops unexpectedly:

1. **On start:** add a new entry at the top with the date, time and time zone,
   who/which agent, and the goal for this session. Mark it `IN PROGRESS`.
2. **While working:** after each meaningful step (a file changed, a test run,
   a decision, a finding), append a bullet to that entry. Record the exact
   commands run and their outcome, the files touched, and anything learned
   that isn't obvious from the code.
3. **On stop (or before your context runs out):** set the entry's status
   (`DONE`, `BLOCKED`, or `PAUSED`) and fill in a **Next steps** list that is
   concrete enough for someone with no other context to continue.
4. When a decision or open question in the sections below changes, update
   this file too, and say so in the log.
5. Never write credentials, tokens, cookies or passwords into this folder,
   the log, or any note. DBS hostnames and dashboard IDs are fine.

If you are taking over, read the latest log entry's Next steps, then add
your own entry saying you have picked it up before changing anything.

## What NGAGE is

NGAGE (NTT Grafana Automated Generator for Excel) is a Python desktop app
(customtkinter, pandas, XlsxWriter) that turns Grafana CSV exports into the
monthly DBS Bank capacity report. Entry point: `app.py` (the README's
`python main.py` is outdated). Build: `pyinstaller-compile.ps1` (PyInstaller)
or `compile.bat` (Nuitka); target is Windows.

- `view/main.py`: UI. `MainView.insertOnDev()` auto-loads CSVs from
  `.env.toml` `[sourceFiles]` when `DEV = true`; `pick_file()` reads a CSV
  with `skiprows=1` (Grafana's `Table,,,,,` first line).
- `helper/processing.py`: unit normalisation, lookup-table merges.
- `helper/readconfig.py`: `config.ini` (colour bands) lives in the temp dir
  `%TEMP%/86c9817f304beed29e7faf6019dd3864/`, not in the repo.
- `sample_data/`: 21 dummy input CSVs and a `LookupTable.xlsx`.

The folder is not a git repository. Don't delete or rewrite existing files
without the owner's (Allen's) OK.

## Current workstream: Grafana auto fetch

Goal: replace the manual step (open each Grafana panel → Inspect → Data →
Download CSV) with a script. Design: `docs/grafana-auto-fetch-handover.md`.
Proof of concept details and run steps: `docs/grafana-fetch-poc.md`.

### Decisions (confirmed by Allen, 2026-12-17)

- **Browser automation only** (Playwright driving the installed Edge/Chrome
  via `channel=`). The Grafana API / service account tokens are ruled out by
  DBS. Do not reuse browser cookies to call the API. The run is attended:
  the user signs in by hand, and the script never handles credentials.
- **Grafana 12.4.3**, `https://reggraf.sgp.dbs.com:3000`, `orgId=6`. Panel
  deep links use `viewPanel=panel-<id>`.
- **Production dashboards** (the Dev one, `DEVVkozfnBnk`, is dropped):
  | Input | Dashboard uid | Panel |
  |---|---|---|
  | Branch/Building/Enterprise/Extranet/IDC bw-in | Ops Metrics `VkozfnBnk` | 82 |
  | same, bw-out | Ops Metrics `VkozfnBnk` | 84 |
  | F5 pdc-cpu | F5 CPU `3GjetB87k` | 2 |
  | F5 sdc-cpu | F5 CPU `3GjetB87k` | 4 |
  | F5 mem | F5 Memory `TsNa5BUnz` | 2 |
- **Tower variable** selects the category: Branch→`BRANCH`,
  Building→`BUILDING`, Enterprise→`ENT`, Extranet→`EXTRANET`, IDC→`IDC`.
  Always set `var-Tower` (the saved default is OBWAN). **Fetch one Tower at a
  time**, because all at once is too much data.
- **hwtype**: select all values. The list is dynamic and has no "All" option,
  so the fetcher reads the live dropdown and passes every value.
- **Time range**: all panels use `timeShift 1M/M`. To get report month M,
  send a one-hour range at the start of month M+1 (done by
  `shifted_range_ms`). Time zone Asia/Jakarta.
- **Parked**: PCLD (ignore for now), Firewall (needs an external
  Elasticsearch datasource), F5 bw-in/bw-out (source unknown).

### Open questions

- Source of F5 bw-in/bw-out (maybe Tower `DC-ADN`?).
- Firewall dashboards (cpu, mem, con-cp, con-noncp).
- Whether Grafana 12's CSV still starts with `Table,...` and keeps the
  formatted `95 Percentile` (`410.0000 Mb/s`) that NGAGE parses.
- F5 dashboards use the browser time zone and 30-day buckets (not calendar
  months), which may give 2 rows per device in a 31-day month.
- DBS/NTT confirmation that UI automation is allowed on the target machine.

## How to run and test

```
pip install playwright                       # uses installed Edge/Chrome
copy grafana.toml.sample grafana.toml        # cp on macOS/Linux
python -m helper.grafana_fetch --print-urls  # dry run
python -m helper.grafana_fetch --only Branch.bw-in [--month YYYY-MM]
python tools/grafana_mock/simulate.py        # offline test, dummy data
```

`simulate.py` must print `SIMULATION PASSED`. Run it after every change to
`helper/grafana_fetch.py`. Agents usually can't reach the DBS Grafana; the
owner runs the real fetch and sends back `fetch-logs/<time>/run.log` and any
`*-page.json`. Use those to fix selectors, and record each round in the log.

## Notion

The owner tracks this work in Notion (task "DBS Dashboard Housekeeping +
Revamp" and the Daily Work Log). If you have Notion access, add a dated entry
there too. Never put credentials into Notion.
