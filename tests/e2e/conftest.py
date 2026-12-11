"""Browser tests of the web UI.

They record ``examples/image_pipeline`` once, serve it on a free port and
drive the UI with Playwright. Without Playwright or its Chromium they are
skipped:

    pip install -e ".[dev,e2e]"
    python -m playwright install chromium
    pytest -m e2e
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "image_pipeline"


def pytest_collection_modifyitems(items):
    for item in items:
        if Path(str(item.fspath)).parent == Path(__file__).parent:
            item.add_marker(pytest.mark.e2e)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def base_url(tmp_path_factory) -> str:
    pytest.importorskip("numpy")  # the example needs it
    import uvicorn

    from pyvistrace.server import create_app

    db = tmp_path_factory.mktemp("e2e") / "trace.db"
    # a separate process, like a user would record it
    subprocess.run([sys.executable, "-m", "pyvistrace", "run", "--db", str(db), "--root", str(EXAMPLE),
                    str(EXAMPLE / "main.py")], check=True, capture_output=True, timeout=300)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(EXAMPLE, db), host="127.0.0.1", port=port,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        # PYVISTRACE_E2E_CHROME: use an existing Chromium/Chrome instead of Playwright's own
        exe = os.environ.get("PYVISTRACE_E2E_CHROME") or None
        try:
            b = p.chromium.launch(executable_path=exe)
        except Exception as exc:  # noqa: BLE001 - any launch failure means "no browser here"
            first = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
            msg = (f"Chromium not available ({first}); run `python -m playwright install chromium` "
                   "or set PYVISTRACE_E2E_CHROME to a Chrome/Chromium executable")
            if os.environ.get("PYVISTRACE_E2E_REQUIRED"):  # CI: a missing browser is a failure
                pytest.fail(msg)
            pytest.skip(msg)
        yield b
        b.close()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if call.when == "call":
        item.e2e_failed = report.failed
    return report


@pytest.fixture
def page(request, browser, base_url):
    """A fresh page; fails the test on any uncaught error in the page and keeps
    a screenshot of failed tests in e2e-failures/."""
    ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
    pg = ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    yield pg
    if getattr(request.node, "e2e_failed", False):
        out = REPO / "e2e-failures"
        out.mkdir(exist_ok=True)
        pg.screenshot(path=str(out / f"{request.node.name}.png"))
    ctx.close()
    assert not errors, f"errors in the page: {errors}"
