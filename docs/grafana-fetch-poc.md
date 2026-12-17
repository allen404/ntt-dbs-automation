# Grafana auto fetch: proof of concept (Branch bandwidth)

Status 2026-12-17: written and simulated against a mock Grafana with dummy
data. Not yet run against the real DBS Grafana.

## Files

- `helper/grafana_fetch.py`: the fetcher (new; no existing NGAGE file changed).
- `grafana.toml.sample`: config. Copy to `grafana.toml`. Holds only Branch
  bw-in/bw-out for now (Ops Metrics `VkozfnBnk`, panels 82/84, Tower BRANCH).
- `tools/grafana_mock/`: mock Grafana + `simulate.py` to test offline.

No credentials anywhere. You sign in to Grafana by hand in the browser window
the script opens; the login is kept in a separate browser profile under
NGAGE's temp folder, so later runs usually skip it.

## Setup (once, on the machine that can reach Grafana)

```
pip install playwright        # no "playwright install": it uses your Edge/Chrome
copy grafana.toml.sample grafana.toml
```

Set `browser_channel` in `grafana.toml` to `msedge` or `chrome`.

## Run

```
python -m helper.grafana_fetch --print-urls                 # dry run: show URLs only
python -m helper.grafana_fetch --only Branch.bw-in          # one export
python -m helper.grafana_fetch --only Branch --month 2026-11
```

Default month is the previous calendar month. Output goes to the
`[sourceFiles]` path in `.env.toml` if present, else `fetched/`.

## Offline simulation

```
python tools/grafana_mock/simulate.py            # headless Chrome
python tools/grafana_mock/simulate.py --show --channel msedge
```

Expect `SIMULATION PASSED`: 3 OK, 1 validation warning, 1 clean 404 failure.

## Logs: what to send back when something fails

Each run writes `fetch-logs/<YYYYMMDD-HHMMSS>/`:

- `run.log`: every step with timestamps, Python/Playwright/browser/Grafana
  versions, URLs opened, HTTP errors and browser console errors (status and
  URL only; never headers, cookies or bodies), the first lines of each CSV,
  and full tracebacks.
- `<Category.key>-page.json` on failure: where the page was, its title, the
  buttons, aria-labels, tabs, alerts and data-testids it showed. This is
  what's needed to fix a selector.
- `<Category.key>.png` / `.html` on failure: screenshot and page HTML.
  **These can contain DBS hostnames and data; check before sharing**, or run
  with `--no-snapshots`.

Send `run.log` and any `*-page.json`.

Each failure line names the step that failed: `read variable options`,
`open panel`, `wait for data`, `open Inspect > Data`, `download`, `validate`.

## How it works

1. Opens Grafana; if the login page shows, waits (default 300 s) for you.
2. Opens the dashboard and reads the live `hwtype` dropdown options (the list
   is dynamic and has no "All"), then builds the panel URL with every value.
3. Opens `/d/VkozfnBnk?orgId=6&viewPanel=panel-82&inspect=panel-82&inspectTab=data&var-Tower=BRANCH&var-hwtype=...`
   with a one-hour range at the start of the month after the report month.
   The panels' `timeShift 1M/M` turns that into exactly the report month.
4. Clicks Download CSV. If the inspect URL params are ignored, falls back to
   panel menu > Inspect > Data.
5. Checks the file: line 1 is `Table,...` (NGAGE skips it), columns
   `Hostname, Interface, 95 Percentile` exist, at least one data row.

## Not verified yet (needs the real Grafana)

- Selectors on Grafana 12.4.3: the hwtype picker test id, the inspect URL
  params, the Download CSV label, the panel menu.
- Whether Grafana 12's CSV still starts with the `Table,...` line.
- Whether the downloaded "95 Percentile" is formatted (`410.0000 Mb/s`), which
  NGAGE's parser needs.
- How long a BRANCH export takes; `load_timeout_s` may need raising.
