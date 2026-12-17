"""Fetch Grafana panel CSVs by driving the user's own logged-in browser.

Proof of concept for the NGAGE "Grafana auto fetch" handover
(docs/grafana-auto-fetch-handover.md). It repeats what the engineer does by
hand: open a panel, Inspect -> Data -> Download CSV. It never calls the
Grafana API, never reads or reuses cookies or tokens, and never types
credentials: if Grafana shows its login page, the user signs in by hand.

Run one export from the NGAGE folder:

    python -m helper.grafana_fetch --only Branch.bw-in
    python -m helper.grafana_fetch --only Branch --month 2026-11

Config lives in grafana.toml (see grafana.toml.sample).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import platform
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import toml

log = logging.getLogger("grafana_fetch")


def setup_logging(log_dir: Path, verbose: bool = True) -> Path:
    """Log to the console and to <log_dir>/run.log. Returns log_dir."""
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    log.setLevel(logging.DEBUG)
    log.handlers.clear()
    fh = logging.FileHandler(log_dir / "run.log", encoding="utf-8")
    fh.setFormatter(fmt)
    fh.setLevel(logging.DEBUG)
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    log.addHandler(fh)
    log.addHandler(ch)
    return log_dir

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #


@dataclass
class Panel:
    category: str  # NGAGE category, e.g. "Branch"
    key: str  # NGAGE key, e.g. "bw-in"
    dashboard_uid: str
    panel_id: int
    vars: dict[str, str | list[str]] = field(default_factory=dict)
    # Multi-value variables whose every option should be selected
    # (read live from the dashboard's dropdown, because the list is dynamic).
    select_all_vars: list[str] = field(default_factory=list)
    expected_columns: list[str] = field(default_factory=list)
    output: str | None = None

    @property
    def name(self) -> str:
        return f"{self.category}.{self.key}"


@dataclass
class GrafanaConfig:
    base_url: str
    org_id: int | None
    timezone: str
    browser_channel: str
    download_button_label: str
    login_timeout_s: int
    load_timeout_s: int
    profile_dir: Path
    output_dir: Path
    panels: list[Panel]


def load_config(path: Path, env_path: Path | None = None) -> GrafanaConfig:
    raw = toml.load(path)
    g = raw["grafana"]
    source_files = {}
    if env_path and env_path.is_file():
        source_files = toml.load(env_path).get("sourceFiles", {})

    panels: list[Panel] = []
    for category, keys in g.get("panels", {}).items():
        for key, p in keys.items():
            output = p.get("output") or source_files.get(category, {}).get(key)
            panels.append(
                Panel(
                    category=category,
                    key=key,
                    dashboard_uid=p["dashboard_uid"],
                    panel_id=int(p["panel_id"]),
                    vars=p.get("vars", {}),
                    select_all_vars=p.get("select_all_vars", []),
                    expected_columns=p.get("expected_columns", []),
                    output=output,
                )
            )

    from helper.readconfig import AppConfig  # NGAGE's temp dir

    tmp = Path(AppConfig().tmpDir)
    return GrafanaConfig(
        base_url=g["base_url"].rstrip("/"),
        org_id=g.get("org_id"),
        timezone=g.get("timezone", "Asia/Jakarta"),
        browser_channel=g.get("browser_channel", "msedge"),
        download_button_label=g.get("download_button_label", "Download CSV"),
        login_timeout_s=int(g.get("login_timeout_s", 300)),
        load_timeout_s=int(g.get("load_timeout_s", 180)),
        profile_dir=Path(g.get("profile_dir") or tmp / "browser-profile"),
        output_dir=Path(g.get("output_dir") or "fetched"),
        panels=panels,
    )


# --------------------------------------------------------------------------- #
# Time range
# --------------------------------------------------------------------------- #


def previous_month(today: datetime | None = None) -> str:
    today = today or datetime.now()
    first = today.replace(day=1)
    last_month = first - timedelta(days=1)
    return f"{last_month.year:04d}-{last_month.month:02d}"


def shifted_range_ms(report_month: str, tz: str) -> tuple[int, int]:
    """from/to to send so that a panel with timeShift "1M/M" shows report_month.

    The DBS panels shift the picked range back one month and snap it to whole
    months. So we pick a one-hour window at the start of the *following*
    month: shifted back and snapped, it becomes exactly report_month.
    """
    year, month = (int(x) for x in report_month.split("-"))
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    start = datetime(year, month, 1, 0, 0, tzinfo=ZoneInfo(tz))
    end = start + timedelta(hours=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


# --------------------------------------------------------------------------- #
# URLs
# --------------------------------------------------------------------------- #


def panel_url(
    cfg: GrafanaConfig,
    panel: Panel,
    from_ms: int,
    to_ms: int,
    extra_vars: dict[str, list[str]] | None = None,
    inspect: bool = True,
) -> str:
    params: list[tuple[str, str]] = []
    if cfg.org_id is not None:
        params.append(("orgId", str(cfg.org_id)))
    params += [
        ("from", str(from_ms)),
        ("to", str(to_ms)),
        ("timezone", cfg.timezone),
        ("viewPanel", f"panel-{panel.panel_id}"),
    ]
    all_vars: dict[str, list[str]] = {}
    for k, v in panel.vars.items():
        all_vars[k] = v if isinstance(v, list) else [v]
    for k, v in (extra_vars or {}).items():
        all_vars[k] = v
    for k, values in all_vars.items():
        for v in values:
            params.append((f"var-{k}", v))
    if inspect:
        params += [("inspect", f"panel-{panel.panel_id}"), ("inspectTab", "data")]
    return f"{cfg.base_url}/d/{panel.dashboard_uid}?{urlencode(params)}"


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #


def validate_csv(path: Path, expected_columns: list[str]) -> list[str]:
    """Return a list of problems; empty means the file looks usable by NGAGE."""
    problems: list[str] = []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = text.splitlines()
    if not lines:
        return ["file is empty"]
    # NGAGE reads with skiprows=1, so line 1 must be the "Table,,," marker.
    if not lines[0].startswith("Table"):
        problems.append(
            f"line 1 is {lines[0][:60]!r}, not 'Table,...'; NGAGE skips line 1 "
            "and would lose the header"
        )
        header_idx = 0
    else:
        header_idx = 1
    rows = list(csv.reader(io.StringIO("\n".join(lines[header_idx:]))))
    if not rows:
        return problems + ["no header row"]
    header = [h.strip() for h in rows[0]]
    missing = [c for c in expected_columns if c not in header]
    if missing:
        problems.append(f"missing columns {missing}; header is {header}")
    data = [r for r in rows[1:] if any(cell.strip() for cell in r)]
    if not data:
        problems.append("no data rows")
    return problems


# --------------------------------------------------------------------------- #
# Browser
# --------------------------------------------------------------------------- #


def _is_login_page(page) -> bool:
    if "/login" in page.url:
        return True
    try:
        return page.locator("input[type=password]").count() > 0
    except Exception:
        return False


def wait_for_login(page, cfg: GrafanaConfig) -> None:
    home = f"{cfg.base_url}/" + (f"?orgId={cfg.org_id}" if cfg.org_id else "")
    log.debug("Opening home %s", home)
    page.goto(home, wait_until="domcontentloaded")
    if not _is_login_page(page):
        log.info("Already signed in (%s)", page.url)
        return
    log.warning(
        "Login page detected (%s). Please sign in in the browser window; "
        "waiting up to %ss", page.url, cfg.login_timeout_s
    )
    deadline = time.time() + cfg.login_timeout_s
    while time.time() < deadline:
        page.wait_for_timeout(2000)  # not time.sleep: keeps Playwright's events flowing
        if not _is_login_page(page):
            page.wait_for_load_state("domcontentloaded")
            log.info("Signed in, now at %s", page.url)
            return
    raise TimeoutError("Grafana sign-in was not completed in time")


def read_variable_options(page, var_name: str) -> list[str]:
    """Open a dashboard variable's dropdown and read every option's text."""
    picker = page.get_by_test_id(
        f"data-testid template variable value selector {var_name}"
    )
    if picker.count() == 0:
        # Fallback: the combobox next to the variable's label.
        picker = page.locator(f"label:has-text('{var_name}') + *").first
    picker.first.click(timeout=15_000)
    options = page.get_by_role("option")
    options.first.wait_for(timeout=15_000)
    texts = [t.strip() for t in options.all_inner_texts()]
    page.keyboard.press("Escape")
    skip = {"", "All", "Select all", "Selected"}
    return [t for t in dict.fromkeys(texts) if t not in skip]


def check_page_ok(page, response, what: str) -> None:
    """Fail fast with a clear message when Grafana answers with an error page
    (dashboard not found, no permission, server error)."""
    status = response.status if response else None
    alerts = []
    try:
        page.wait_for_timeout(1500)
        alerts = [a.strip()[:200] for a in page.get_by_role("alert").all_inner_texts() if a.strip()]
    except Exception:
        pass
    if status and status >= 400:
        raise RuntimeError(f"{what}: HTTP {status}; page alerts: {alerts or 'none'}")
    bad = [a for a in alerts if re.search(
        r"not found|permission|access denied|error|failed", a, re.I)]
    if bad:
        raise RuntimeError(f"{what}: Grafana shows {bad}")
    if alerts:
        log.debug("%s: alerts on page (not fatal): %s", what, alerts)


def open_inspect_data(page, panel: Panel, cfg: GrafanaConfig):
    """Return the Download CSV button, opening Inspect -> Data if needed."""
    button = page.get_by_role("button", name=cfg.download_button_label)
    try:
        button.wait_for(timeout=20_000)
        log.debug("Download button found via inspect URL")
        return button
    except Exception:
        pass
    # Fallback: the inspect URL params were ignored; use the panel menu.
    page.keyboard.press("Escape")
    header = page.locator("[data-testid*='Panel header']").first
    log.info("Download button not shown via URL; trying panel menu > Inspect > Data")
    header.hover(timeout=15_000)
    page.get_by_role("button", name=re.compile(r"^Menu for panel")).first.click(timeout=15_000)
    page.get_by_role("menuitem", name="Inspect").first.click(timeout=15_000)
    tab = page.get_by_role("tab", name="Data")
    if tab.count():
        tab.first.click()
    button.wait_for(timeout=20_000)
    return button


def wait_for_panel_data(page, cfg: GrafanaConfig) -> None:
    """Wait for Grafana to finish querying (no loading spinner)."""
    deadline = time.time() + cfg.load_timeout_s
    try:
        page.wait_for_load_state("networkidle", timeout=cfg.load_timeout_s * 1000)
    except Exception:
        log.warning("Page never went network-idle in %ss; continuing",
                    cfg.load_timeout_s)
    spinner = page.locator("[aria-label='Panel loading bar'], [data-testid*='loading']")
    while time.time() < deadline and spinner.count() > 0:
        page.wait_for_timeout(1000)


def grafana_build_info(page) -> dict:
    """Grafana version as the page itself reports it (no API call)."""
    try:
        return page.evaluate(
            "() => { const b = window.grafanaBootData?.settings?.buildInfo || {};"
            " return {version: b.version, commit: b.commit, edition: b.edition}; }"
        )
    except Exception as err:
        return {"error": str(err)}


def dump_failure(page, log_dir: Path, name: str, snapshots: bool) -> None:
    """Write what is needed to fix a failing step: where the page was, what
    controls it showed, and (optionally) a screenshot and the page HTML.

    Screenshots and HTML can contain DBS hostnames and data; check them
    before sharing. Use --no-snapshots to skip them.
    """
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
    info: dict = {"url": None, "title": None}
    try:
        info["url"] = page.url
        info["title"] = page.title()
        info["buttons"] = [
            t.strip() for t in page.get_by_role("button").all_inner_texts() if t.strip()
        ][:80]
        info["button_aria_labels"] = page.eval_on_selector_all(
            "button[aria-label]", "els => els.map(e => e.getAttribute('aria-label'))"
        )[:80]
        info["tabs"] = [t.strip() for t in page.get_by_role("tab").all_inner_texts()]
        info["testids"] = sorted(set(page.eval_on_selector_all(
            "[data-testid]", "els => els.map(e => e.getAttribute('data-testid'))"
        )))[:200]
        info["visible_alerts"] = [
            t.strip()[:300] for t in page.get_by_role("alert").all_inner_texts()
        ]
    except Exception as err:
        info["dump_error"] = str(err)
    (log_dir / f"{safe}-page.json").write_text(json.dumps(info, indent=2), "utf-8")
    log.error("Page state at failure: url=%s title=%r", info.get("url"), info.get("title"))
    log.error("  buttons: %s", info.get("buttons"))
    log.error("  aria-labels: %s", info.get("button_aria_labels"))
    log.error("  tabs: %s", info.get("tabs"))
    log.error("  alerts: %s", info.get("visible_alerts"))
    log.debug("  data-testids: %s", info.get("testids"))
    if snapshots:
        try:
            page.screenshot(path=str(log_dir / f"{safe}.png"), full_page=True)
            (log_dir / f"{safe}.html").write_text(page.content(), "utf-8")
            log.error("  screenshot + html saved as %s.png / %s.html", safe, safe)
        except Exception as err:
            log.error("  could not save screenshot/html: %s", err)


def attach_page_logging(page) -> None:
    """Log browser console errors and failed requests (method, URL, status
    only; never headers, cookies or bodies)."""
    def on_console(msg):
        if msg.type in ("error", "warning"):
            log.debug("browser console %s: %s", msg.type, msg.text[:500])

    def on_response(resp):
        if resp.status >= 400:
            log.debug("HTTP %s %s %s", resp.status, resp.request.method, resp.url[:300])

    def on_failed(req):
        log.debug("request failed %s %s: %s", req.method, req.url[:300], req.failure)

    page.on("console", on_console)
    page.on("response", on_response)
    page.on("requestfailed", on_failed)


def fetch_panels(
    cfg: GrafanaConfig,
    panels: list[Panel],
    report_month: str,
    log_dir: Path,
    headless: bool = False,
    snapshots: bool = True,
) -> dict[str, list[str]]:
    from playwright.sync_api import sync_playwright

    from_ms, to_ms = shifted_range_ms(report_month, cfg.timezone)
    log.info("Time range sent: from=%s to=%s (%s .. %s %s); panels shift it to %s",
             from_ms, to_ms,
             datetime.fromtimestamp(from_ms / 1000, ZoneInfo(cfg.timezone)).isoformat(),
             datetime.fromtimestamp(to_ms / 1000, ZoneInfo(cfg.timezone)).isoformat(),
             cfg.timezone, report_month)
    results: dict[str, list[str]] = {}
    cfg.profile_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        log.info("Launching browser channel=%s profile=%s", cfg.browser_channel, cfg.profile_dir)
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(cfg.profile_dir),
            channel=cfg.browser_channel,
            headless=headless,
            accept_downloads=True,
            viewport={"width": 1600, "height": 1000},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(60_000)
        attach_page_logging(page)
        try:
            log.info("Browser version: %s", ctx.browser.version if ctx.browser else "n/a")
            wait_for_login(page, cfg)
            log.info("Grafana build info: %s", grafana_build_info(page))
            for i, panel in enumerate(panels, 1):
                label = f"[{i}/{len(panels)}] {panel.name}"
                step = "start"
                t0 = time.time()
                try:
                    extra: dict[str, list[str]] = {}
                    if panel.select_all_vars:
                        step = "read variable options"
                        resp = page.goto(
                            panel_url(cfg, panel, from_ms, to_ms, inspect=False),
                            wait_until="domcontentloaded",
                        )
                        check_page_ok(page, resp, "opening dashboard")
                        for var in panel.select_all_vars:
                            values = read_variable_options(page, var)
                            if not values:
                                raise RuntimeError(f"no options found for {var}")
                            extra[var] = values
                            log.info("%s %s: %d values %s", label, var, len(values), values)
                    url = panel_url(cfg, panel, from_ms, to_ms, extra)
                    step = "open panel"
                    log.info("%s opening %s", label, url)
                    resp = page.goto(url, wait_until="domcontentloaded")
                    log.debug("%s landed on %s", label, page.url)
                    if _is_login_page(page):
                        wait_for_login(page, cfg)
                        resp = page.goto(url, wait_until="domcontentloaded")
                    check_page_ok(page, resp, "opening panel")
                    step = "wait for data"
                    wait_for_panel_data(page, cfg)
                    log.debug("%s data loaded after %.1fs", label, time.time() - t0)
                    step = "open Inspect > Data"
                    button = open_inspect_data(page, panel, cfg)
                    step = "download"
                    with page.expect_download(timeout=cfg.load_timeout_s * 1000) as dl:
                        button.click()
                    out = Path(
                        panel.output
                        or cfg.output_dir
                        / f"{panel.category.lower()}_{panel.key.replace('-', '_')}.csv"
                    )
                    out.parent.mkdir(parents=True, exist_ok=True)
                    dl.value.save_as(out)
                    log.info("%s saved %s (%d bytes, suggested name %r)", label, out,
                             out.stat().st_size, dl.value.suggested_filename)
                    step = "validate"
                    head = out.read_text(encoding="utf-8-sig", errors="replace").splitlines()
                    log.debug("%s first lines: %s", label, head[:3])
                    log.info("%s %d lines in file", label, len(head))
                    problems = validate_csv(out, panel.expected_columns)
                    results[panel.name] = problems
                    if problems:
                        log.warning("%s CHECK: %s", label, "; ".join(problems))
                    else:
                        log.info("%s OK in %.1fs", label, time.time() - t0)
                except Exception as err:  # report all failures at the end
                    first = str(err).splitlines()[0] if str(err) else ""
                    results[panel.name] = [f"failed at step '{step}': {type(err).__name__}: {first}"]
                    log.error("%s FAILED at step '%s': %s: %s", label, step,
                              type(err).__name__, first)
                    log.debug("%s full error:", label, exc_info=True)
                    dump_failure(page, log_dir, panel.name, snapshots)
        finally:
            ctx.close()
    return results


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", default="grafana.toml")
    ap.add_argument("--env", default=".env.toml", help="for [sourceFiles] paths")
    ap.add_argument("--month", default=None, help="report month YYYY-MM "
                    "(default: previous calendar month)")
    ap.add_argument("--only", action="append", default=[],
                    help="Category or Category.key, repeatable (e.g. Branch.bw-in)")
    ap.add_argument("--print-urls", action="store_true",
                    help="only print the URLs that would be opened")
    ap.add_argument("--log-dir", default="fetch-logs",
                    help="a timestamped run folder is created inside it")
    ap.add_argument("--no-snapshots", action="store_true",
                    help="on failure, skip the screenshot and page HTML "
                         "(they can contain DBS data)")
    ap.add_argument("--quiet", action="store_true", help="console shows INFO only")
    args = ap.parse_args(argv)

    log_dir = setup_logging(
        Path(args.log_dir) / datetime.now().strftime("%Y%m%d-%H%M%S"),
        verbose=not args.quiet,
    )
    log.info("NGAGE grafana_fetch | python %s | %s %s | argv=%s",
             platform.python_version(), platform.system(), platform.release(),
             argv if argv is not None else sys.argv[1:])
    try:
        import playwright
        from importlib.metadata import version
        log.info("playwright %s", version("playwright"))
    except Exception as err:
        log.error("playwright is not installed: %s", err)

    cfg = load_config(Path(args.config), Path(args.env))
    log.info("Config %s: base_url=%s org_id=%s tz=%s channel=%s, %d panels",
             args.config, cfg.base_url, cfg.org_id, cfg.timezone,
             cfg.browser_channel, len(cfg.panels))
    month = args.month or previous_month()
    panels = [
        p for p in cfg.panels
        if not args.only or p.category in args.only or p.name in args.only
    ]
    if not panels:
        log.error("No panels match --only %s; known: %s", args.only,
                  [p.name for p in cfg.panels])
        return 2

    if args.print_urls:
        f, t = shifted_range_ms(month, cfg.timezone)
        for p in panels:
            log.info("%s %s", p.name, panel_url(cfg, p, f, t))
        return 0

    log.info("Report month %s; %d panel(s): %s", month, len(panels),
             [p.name for p in panels])
    try:
        results = fetch_panels(cfg, panels, month, log_dir,
                               snapshots=not args.no_snapshots)
    except Exception:
        log.exception("Run aborted")
        log.info("Logs: %s", log_dir.resolve())
        return 3
    bad = {k: v for k, v in results.items() if v}
    log.info("Summary (%d ok, %d with problems):", len(results) - len(bad), len(bad))
    for name, problems in results.items():
        log.info("  %s: %s", name, "OK" if not problems else "; ".join(problems))
    log.info("Logs: %s  (send me run.log and any *-page.json)", log_dir.resolve())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
