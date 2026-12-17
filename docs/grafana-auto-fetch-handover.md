# NGAGE: automating the Grafana CSV export (handover)

Status as of 2026-12-17: design agreed, not started. The inputs listed under "Open inputs" are still needed before building.

## 1. Background

**NGAGE** (NTT Grafana Automated Generator for Excel) is a Python desktop app (customtkinter, pandas, XlsxWriter). It is packaged with PyInstaller, and NTT uses it to build the monthly capacity report for DBS Bank.

The current workflow has two halves:

1. **Manual (the part to automate):** an engineer opens each Grafana panel, sets the report period, and runs *Inspect → Data → Download CSV*. That gives 22 CSV files.
2. **Already automated:** NGAGE loads the 22 CSVs, joins them with `LookupTable.xlsx` (one sheet per category), normalises bandwidth units, applies the colour bands from `config.ini`, and writes one Excel report.

### The 22 inputs

| Category | Keys (file) |
|---|---|
| Branch, Building, Enterprise, Extranet, IDC, PCLD | `bw-in`, `bw-out` |
| F5 | `bw-in`, `bw-out`, `pdc-cpu`, `sdc-cpu`, `mem` |
| Firewall | `cpu`, `mem`, `con-cp`, `con-noncp` |

The CSV format is Grafana's own table export. Line 1 is always `Table,,,,,`, and NGAGE skips it with `read_file(skipRows=1)`. Then comes a header row, for example:

```
Table,,,,,
Hostname,Interface,95 Percentile
ent-sw-01,GigabitEthernet1/0/1,3500.00 Mb/s
```

```
Table,,,,,
Time,Hostname,CPU 95%
2026-06-01,fw-01,45.20%
```

Sample files are in `sample_data/`.

### Relevant code

- `app.py`: `App` class. `environment()` loads `.env.toml`.
- `.env.toml` (see `.env.toml.sample`): `[sourceFiles.<Category>]` maps each key to a CSV path.
- `view/main.py`:
  - `MainView.insertOnDev()` walks `env["sourceFiles"]` and calls `pick_file(..., filePath=...)` for every entry. Today it runs only when `DEV = true`. It is the natural hook for loading fetched files automatically.
  - `MainView.pick_file()` reads the CSV through `FileHandler.read_file(skipRows=1)` and fills the matching entry field.
- `helper/filehandler.py`: `FileHandler` handles file dialogs, CSV/Excel reading and Excel export.
- `helper/processing.py`: unit normalisation and percentile processing.

## 2. Decision: browser automation, not the API

- **Grafana API (service account token): ruled out.** DBS access restrictions do not allow a token. Do not design around `/api/ds/query`, and do not reuse the browser session cookie to call the API, which would get around the same restriction.
- **Querying the backend datasource directly: assumed unavailable** for the same reason.
- **Chosen approach: browser automation with Playwright (Python)**, driving the user's own logged-in browser. It does exactly what the engineer does by hand: it opens each panel's Inspect → Data view and clicks *Download CSV*.

Why it fits:

- It needs no new access, only the user's normal Grafana login.
- The downloaded CSV is identical to today's manual export, panel transformations and the `Table,,,,,` line included. NGAGE's processing does not change.

Why Playwright rather than Selenium: it has built-in download capture (`expect_download`), automatic waiting, and persistent browser profiles for keeping logins.

## 3. Design

### 3.1 New module: `helper/grafana_fetch.py`

The flow for each run:

1. **Launch** a persistent context on the installed browser:
   `p.chromium.launch_persistent_context(user_data_dir=PROFILE_DIR, channel="msedge" or "chrome", headless=False)`.
   - Use `channel=` so Playwright drives the Edge or Chrome already on the machine. Do **not** depend on `playwright install` downloading Chromium, which the bank proxy or endpoint protection will likely block. This also keeps the PyInstaller build small.
   - Store `PROFILE_DIR` under the app's temp dir (`AppConfig.tmpDir`, `%TEMP%/86c9817f304beed29e7faf6019dd3864/`), for example `.../browser-profile`.
2. **Login check.** Open the Grafana home page. If the login or SSO page appears, keep the window open and wait for the user to sign in by hand, MFA included, until the home page loads or a timeout passes. Never store or type credentials.
3. **For each panel in the panel map** (3.2), go straight to:
   ```
   {base_url}/d/{dashboard_uid}?viewPanel={panel_id}&inspect={panel_id}&inspectTab=data&from={from_ms}&to={to_ms}
   ```
   Add any template variables the dashboard needs (`&var-<name>=<value>`).
4. **Download:**
   ```python
   with page.expect_download() as dl:
       page.get_by_role("button", name=download_button_label).click()
   dl.value.save_as(output_path)
   ```
5. **Validate** each saved file: line 1 starts with `Table`, the header row has the expected columns, and there is at least one data row. Report every failure at the end with its category and key, rather than stopping at the first error.
6. **Write** the files to the paths in `[sourceFiles]`, so the existing loading code picks them up.

### 3.2 Panel map (config, not code)

Keep the panel map in `.env.toml`, or in a separate `grafana.toml` next to it, so that a Grafana change means editing config, not rebuilding:

```toml
[grafana]
base_url = "https://<grafana-host>"
browser_channel = "msedge"          # or "chrome"
download_button_label = "Download CSV"
login_timeout_s = 300

[grafana.panels.Firewall.cpu]
dashboard_uid = "<uid>"
panel_id = 12
vars = { }                          # optional template variables
# output path comes from [sourceFiles.Firewall].cpu
```

That is one entry per row of the 22-input table above.

### 3.3 Time range

Get the report period from the UI (default: the previous calendar month). Convert it to epoch milliseconds in the timezone the report uses (to be confirmed), and send the same `from`/`to` to every panel so all files cover the same window.

### 3.4 UI integration (`view/main.py`)

- Add a **"Fetch from Grafana"** button and a period picker.
- Run the fetch on a background thread so the Tk main loop stays responsive. Post progress ("Firewall cpu ✓ 7/22") back to the UI with `after()`.
- When it finishes, load the files with the same logic as `insertOnDev()`. Refactor that logic into a method that does not depend on `DEV` and call it from both places.
- The fetch is **attended**: a visible browser, run while the engineer is at the machine. An unattended or scheduled run is out of scope, because session expiry and MFA make it unreliable, and it is more likely to raise policy questions.

### 3.5 Packaging

- Add `playwright` to `requirements.txt`, then check that `pyinstaller-compile.ps1` and `compile.bat` bundle its driver. Playwright for Python ships a Node-based driver that PyInstaller has to include.
- No bundled browser is needed because `channel=` uses the installed one.

## 4. Risks and mitigations

| Risk | Mitigation |
|---|---|
| A Grafana upgrade changes the Inspect UI or the button label | Button label and URL parameters live in config. Validation reports which panel failed. |
| Session expires mid-run | The login check runs first. If a later step lands on the login page, pause and ask the user to sign in again, then resume. |
| Bank policy on UI automation on VDI or jump hosts | **Get confirmation from DBS or NTT before deploying.** The token was refused for access reasons, and automation could fall under similar rules. |
| Grafana time zone differs from the report time zone | Confirm the dashboard time zone and set `&timezone=` if needed. |
| A panel needs scrolling or lazy loading before the data appears | Using `viewPanel` with `inspect` isolates the panel. Wait for the data table before clicking. |

## 5. Open inputs (needed from the engineer)

1. The Grafana version, from the page footer or Help → About. It decides the Inspect drawer layout and button label.
2. For each of the 22 panels: the dashboard URL (with UID) and panel ID (`viewPanel=<id>` from the panel's View or Share link), plus any template variables. Hostnames can be redacted.
3. The browser available on the target machine (Edge or Chrome) and whether it is managed by policy.
4. Whether Python packages can be installed on the target machine, or whether everything must ship inside the PyInstaller executable.
5. The report period convention (calendar month? time zone?).
6. Confirmation that UI automation of Grafana is allowed on the target machine.

## 6. Out of scope

- Any change to how NGAGE processes the CSVs or formats the Excel output.
- The Grafana API, service account tokens, and reusing session cookies.
- Unattended or scheduled runs.

## 7. Suggested order of work

1. Build a proof of concept for one panel (say, Firewall CPU): log in with a persistent profile, go to the URL, download, and compare the file byte-for-byte with a manual export.
2. Add the panel-map config and loop over all 22 panels, with validation.
3. Integrate the UI: button, period picker, background thread, auto-load.
4. Package with PyInstaller and test on a machine set up like the DBS target.
