"""Run grafana_fetch against the mock Grafana with dummy data.

From the NGAGE folder:
    python tools/grafana_mock/simulate.py              # headless, uses Chrome
    python tools/grafana_mock/simulate.py --show --channel msedge

Covers: login wait, inspect-by-URL, panel-menu fallback, slow panel,
CSV without the 'Table' line (validation warning), missing dashboard (404).
"""
import argparse
import copy
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from helper import grafana_fetch as g  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8766)
ap.add_argument("--channel", default="chrome")
ap.add_argument("--show", action="store_true", help="show the browser window")
args = ap.parse_args()

server = subprocess.Popen(
    [sys.executable, str(Path(__file__).with_name("server.py")), str(args.port)]
)
time.sleep(1)
base = f"http://127.0.0.1:{args.port}"
try:
    log_dir = g.setup_logging(ROOT / "fetch-logs" / ("sim-" + time.strftime("%Y%m%d-%H%M%S")))
    cfg = g.GrafanaConfig(
        base_url=base, org_id=6, timezone="Asia/Jakarta",
        browser_channel=args.channel, download_button_label="Download CSV",
        login_timeout_s=30, load_timeout_s=10,
        profile_dir=ROOT / "fetch-logs" / "sim-profile",
        output_dir=ROOT / "fetch-logs" / "sim-out", panels=[],
    )
    template = g.Panel(
        category="Branch", key="", dashboard_uid="", panel_id=82,
        vars={"Tower": "BRANCH", "Device": "$__all", "Interface": "$__all"},
        select_all_vars=["hwtype"],
        expected_columns=["Hostname", "Interface", "95 Percentile"],
    )
    panels = []
    for uid, key in [("url", "inspect-url"), ("menu", "menu-fallback"),
                     ("slow", "slow-load"), ("notable", "no-Table-line"),
                     ("missing", "404-dashboard")]:
        p = copy.deepcopy(template)
        p.dashboard_uid, p.key = uid, key
        panels.append(p)
    # Simulate the user finishing sign-in 4 seconds in.
    threading.Thread(
        target=lambda: (time.sleep(4), urllib.request.urlopen(base + "/signin")),
        daemon=True,
    ).start()
    results = g.fetch_panels(cfg, panels, "2026-11", log_dir, headless=not args.show)
    expected = {"inspect-url": True, "menu-fallback": True, "slow-load": True,
                "no-Table-line": False, "404-dashboard": False}
    ok = all((not results[f"Branch.{k}"]) == v for k, v in expected.items())
    print("\nSIMULATION", "PASSED" if ok else "FAILED", "| logs:", log_dir)
    sys.exit(0 if ok else 1)
finally:
    server.terminate()
