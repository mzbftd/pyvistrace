"""Regenerate the README screenshots in docs/screenshots/.

Records examples/image_pipeline, serves it and captures the UI with Playwright:

    pip install -e ".[dev,e2e]" && python -m playwright install chromium
    python scripts/screenshots.py [--chrome PATH]
"""
from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "image_pipeline"


def serve(db: Path) -> tuple[str, object]:
    import uvicorn

    from pyvistrace.server import create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(EXAMPLE, db), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}/", server


def settle(page):
    """Wait until layout and fit-to-view are done."""
    page.wait_for_selector(".react-flow__node")
    page.wait_for_function("""() => {
      const r = [...document.querySelectorAll('.react-flow__edge-path, .react-flow__node')]
        .map(e => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].map(Math.round).join(); })
        .join('|');
      const same = r !== '' && r === window.__lastLayout;
      window.__lastLayout = r;
      return same;
    }""", polling=250)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chrome", help="Chrome/Chromium executable instead of Playwright's own")
    ap.add_argument("--out", default=str(REPO / "docs" / "screenshots"))
    ns = ap.parse_args()
    out = Path(ns.out)
    out.mkdir(parents=True, exist_ok=True)

    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:  # Windows: db still open
        db = Path(tmp) / "trace.db"
        subprocess.run([sys.executable, "-m", "pyvistrace", "run", "--db", str(db), "--root", str(EXAMPLE),
                        str(EXAMPLE / "main.py")], check=True, capture_output=True)
        base, server = serve(db)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=ns.chrome)
            page = browser.new_page(viewport={"width": 1440, "height": 860}, device_scale_factor=2)

            # 1. structure: functions of a module and the call chains between them
            page.goto(base + "#focus=filters")
            settle(page)
            page.locator(".chain-row").nth(1).click()  # pin chain B
            page.wait_for_timeout(400)
            page.screenshot(path=str(out / "structure.png"))

            # 2. debugger: back in Pipeline.run after stepping out of the blur step
            page.goto(base + "#focus=main%3APipeline.run")
            settle(page)
            page.locator(".call-row").first.click()
            page.wait_for_selector(".stmt.active")
            page.keyboard.press("n")
            page.wait_for_timeout(300)
            page.keyboard.press("i")
            page.wait_for_function("() => document.querySelector('.fv-title b')?.textContent === 'Pipeline.step'")
            page.keyboard.press("o")
            page.wait_for_function("() => document.querySelector('.fv-title b')?.textContent === 'Pipeline.run'")
            page.wait_for_selector(".edge-last", state="attached")
            page.wait_for_timeout(500)
            page.screenshot(path=str(out / "debugger.png"))

            # 3. an array: open a local of the current step in the inspector
            page.locator(".inspector .vrow-head", has_text="edges").first.click()
            page.wait_for_selector(".inspector .slicer, .inspector .array-img")
            page.wait_for_timeout(800)
            page.screenshot(path=str(out / "array.png"))

            browser.close()
        server.should_exit = True
    for f in sorted(out.glob("*.png")):
        print(f.relative_to(REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())
