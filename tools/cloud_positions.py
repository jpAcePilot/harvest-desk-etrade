"""Run the Positions workflow and print its results as one JSON object (used by Claude for the phone).

  python3 tools/cloud_positions.py refresh|etrade_start|etrade_finish [code]

Prints {"status": "done"|"approve"|"error", "at", "sections", "url"?, "error"?}. Read-only.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scanner.sealed import new_key, unseal  # noqa: E402

def _repo() -> str:
    """owner/name of this checkout's GitHub repository (the one the Positions workflow lives in)."""
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True,
                             cwd=Path(__file__).resolve().parent.parent, timeout=10).stdout.strip()
        m = re.search(r"github\.com[/:]([^/]+/[^/.]+?)(?:\.git)?/?$", url) or re.search(r"/git/([^/]+/[^/.]+?)(?:\.git)?/?$", url)
        if m:
            return m.group(1)
    except Exception:
        pass
    raise SystemExit("Couldn't tell which GitHub repository this is: run it inside your harvest-desk checkout.")


REPO = _repo()


def gh(*args: str, raw: bool = False):
    r = subprocess.run(["gh", "api", *args], capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace").strip()[:200])
    return r.stdout if raw else json.loads(r.stdout or b"null")


def main() -> None:
    step = sys.argv[1] if len(sys.argv) > 1 else "refresh"
    code = sys.argv[2] if len(sys.argv) > 2 else ""
    if step not in ("refresh", "etrade_start", "etrade_finish"):
        raise SystemExit("bad step")
    if step == "etrade_finish" and not re.fullmatch(r"[A-Za-z0-9]{4,12}", code):
        print(json.dumps({"status": "error", "error": "That E*TRADE code doesn't look right. It's the short code E*TRADE shows after you approve."}))
        return
    priv, pub = new_key()
    before = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    gh("-X", "POST", f"repos/{REPO}/actions/workflows/positions.yml/dispatches", "-f", "ref=main",
       "-f", f"inputs[step]={step}", "-f", f"inputs[code]={code}", "-f", f"inputs[reply_key]={pub}", raw=True)
    run = None
    for _ in range(30):
        time.sleep(4)
        runs = gh(f"repos/{REPO}/actions/workflows/positions.yml/runs?per_page=5&event=workflow_dispatch")["workflow_runs"]
        run = next((r for r in runs if r["created_at"] >= before), None)
        if run:
            break
    if not run:
        raise RuntimeError("the Positions job didn't start")
    for _ in range(90):
        if run["status"] == "completed":
            break
        time.sleep(5)
        run = gh(f"repos/{REPO}/actions/runs/{run['id']}")
    files = {}
    for job in gh(f"repos/{REPO}/actions/runs/{run['id']}/jobs")["jobs"]:
        notes = gh(f"repos/{REPO}/check-runs/{job['id']}/annotations?per_page=100")
        parts = sorted((n["title"], n["message"]) for n in notes if str(n.get("title", "")).startswith("hd "))
        if parts:
            files = json.loads(unseal(priv, "".join(m.strip() for _, m in parts)))
    tt, et = files.get("positions_out.json", {}), files.get("etrade_out.json", {})
    res = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if step == "etrade_start":
        if et.get("status") == "approve" and str(et.get("url", "")).startswith("https://us.etrade.com/"):
            res.update(status="approve", url=et["url"])
        else:
            err = ((et.get("sections") or [{}])[0].get("error") or "E*TRADE didn't give an approval link.")
            res.update(status="error", error=err.replace("Couldn't get this part: ", ""))
    else:
        secs = (tt.get("sections") or []) + (et.get("sections") or [])
        if not secs:
            res.update(status="error", error="The Positions job finished without results (" + str(run.get("conclusion")) + ").")
        else:
            res.update(status="done", sections=secs)
    print(json.dumps(res))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(json.dumps({"status": "error", "error": "The cloud couldn't read your positions: " + str(e)[:160]}))
