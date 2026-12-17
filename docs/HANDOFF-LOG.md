# NGAGE handoff log

Newest entry first. Rules are in `AGENTS.md` ("Standing rule"). Copy this
template for a new entry:

```
## YYYY-MM-DD HH:MM TZ: <agent/person>: <goal>   [IN PROGRESS|DONE|BLOCKED|PAUSED]
- step / command / result
Next steps:
1. ...
```

---

## 2026-12-17 15:45 WIB: Claude (claude.ai project "NTT - DBS"): Grafana auto fetch PoC   [PAUSED, waiting on first real run]

- Reviewed `docs/grafana-auto-fetch-handover.md` (design agreed, nothing built).
- Allen supplied dashboard JSONs: Dev Ops Metrics (later dropped) and
  production Ops Metrics `VkozfnBnk`, F5 CPU `3GjetB87k` and F5 Memory
  `TsNa5BUnz`. Decisions are recorded in `AGENTS.md`.
- Findings from the JSON: the bw panels are 82/84, driven by var Tower;
  hwtype defaults to "Cisco Router" only, which silently filters the Device
  "All" list; `timeShift 1M/M` with a 90-day range covers about 4 months (a
  likely cause of NGAGE's duplicate rows); F5 dashboards use the browser time
  zone and 30-day buckets.
- Added (new files only, no existing file changed):
  `helper/grafana_fetch.py`, `grafana.toml.sample` (Branch bw-in/out),
  `docs/grafana-fetch-poc.md`, `tools/grafana_mock/server.py`,
  `tools/grafana_mock/simulate.py`, `AGENTS.md`, `CLAUDE.md`, this log.
- Logging: `fetch-logs/<ts>/run.log` (steps, versions, URLs, HTTP and
  console errors, CSV head, tracebacks). On failure it also writes
  `*-page.json` (buttons, tabs, alerts, testids), a screenshot and the HTML.
- Simulation with headless Chrome against the mock, 5 scenarios: login wait,
  inspect URL, menu fallback, slow load, no-`Table` CSV plus 404. Result:
  `SIMULATION PASSED`. A fetched mock CSV also parsed correctly with NGAGE's
  bw logic.
- Bugs found by the simulation and fixed: (1) `time.sleep` in the login and
  spinner waits blocked Playwright's events, so a sign-in was never noticed
  (now `page.wait_for_timeout`); (2) a missing dashboard surfaced as a
  misleading locator timeout (now `check_page_ok` fails fast with the HTTP
  status and Grafana's alert text).
- Not verified on real Grafana 12.4.3: the hwtype picker test id
  (`data-testid template variable value selector hwtype`), whether the
  `inspect=panel-<id>&inspectTab=data` URL params work, the Download CSV
  label, the panel-menu selectors, and the CSV format.

- 16:00 WIB: initialised git (branch `main`, local only, no remote) with
  Allen's OK and committed the current state as a baseline. Extended
  `.gitignore`: `grafana.toml`, `fetch-logs/`, `fetched/`, `browser-profile/`
  and `.DS_Store` are ignored. The dummy `sample_data/*.csv` and
  `.env.toml.sample` are kept. Still ignored: `.env.toml`, `venv/`, all
  `*.xlsx` (incl. `sample_data/LookupTable.xlsx` and the 2026-07-14 export)
  and `.graphify/`.
- 16:05 WIB: with Allen's OK, now tracking `sample_data/LookupTable.xlsx`
  (`.gitignore` exception). Checked first: it's dummy data (8 sheets,
  hostnames like branch-rtr-01, no credentials). The real lookup table that
  NGAGE uses at run time is copied into its temp dir and isn't in the repo.

Next steps:
1. Allen runs `python -m helper.grafana_fetch --only Branch.bw-in` on the DBS
   machine and sends `run.log` plus any `*-page.json`.
2. Fix selectors from those logs; rerun `simulate.py` (must still pass) and
   update `tools/grafana_mock/server.py` to mirror the real Grafana markup.
3. Compare the fetched CSV with a manual export of the same month; then add
   bw-out and the other Towers (BUILDING, ENT, EXTRANET, IDC) to the config.
4. Add F5 pdc-cpu/sdc-cpu/mem entries (no Tower or hwtype variables).
5. Later: UI button and period picker in `view/main.py`; add Playwright to
   `requirements.txt` and both build scripts; Firewall once its datasource
   is sorted.
