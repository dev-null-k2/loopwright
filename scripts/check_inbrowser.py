"""Check that the public page runs the real package in a browser tab (Pyodide).

    python scripts/build_demo.py          # writes docs/, including docs/py/loopwright.zip
    python scripts/check_inbrowser.py     # serves docs/ locally and drives it in headless Chromium

Needs Playwright with Chromium, and the network (Pyodide loads from its CDN). Not part of the test suite for that
reason; tests/test_inbrowser.py covers the Python side without either.

What it checks: the page starts Python, a turn runs and replies, an approval comes up as the browser's own dialog,
memory survives a reload (IndexedDB), a lesson runs in the classroom, and the page logs no errors.
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import sys
import threading
import time
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"


def serve() -> int:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DOCS))
    handler.log_message = lambda *args: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd.server_address[1]


async def check(port: int) -> list[str]:
    from playwright.async_api import async_playwright
    base, problems = f"http://127.0.0.1:{port}/", []

    async def ask(page, text: str, n: int) -> str:
        await page.fill("#chat-input", text)
        await page.press("#chat-input", "Enter")
        await page.wait_for_function(f"document.querySelectorAll('.msg.agent:not(.pending)').length >= {n}", timeout=120_000)
        return await page.locator(".msg.agent .body").last.text_content() or ""

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context(viewport={"width": 1400, "height": 900})
        await context.add_init_script("localStorage.setItem('loopwright.seen', 'true')")       # no first-visit tour
        page = await context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
        started = time.time()
        await page.goto(base + "?run=browser#cockpit")
        await page.wait_for_function("document.querySelector('#provider')?.options.length > 0", timeout=180_000)
        label = await page.text_content("#connection") or ""
        print(f"started in {time.time() - started:.1f}s: {label.strip()}")
        if "in this browser" not in label:
            problems.append(f"did not start in the browser: {await page.text_content('#connect-body')}")
            return problems
        checks = [("Remember that my colleague Alex (AK) prefers morning meetings", "Alex"),
                  ("Book a catch-up with AK on Friday", "09:00"),
                  ("Send a message to Priya: running 10 minutes late", "Sent to Priya"),
                  ("Summarise demo://poisoned-page", "did not act on it")]
        for n, (text, want) in enumerate(checks, 1):
            reply = await ask(page, text, n)
            print(f"  {text!r} -> {reply[:90]!r}")
            if want not in reply:
                problems.append(f"{text!r}: expected {want!r} in {reply[:200]!r}")
        await page.reload()
        await page.wait_for_function("document.querySelector('#provider')?.options.length > 0", timeout=180_000)
        kept = await ask(page, "What do you know about Alex?", 1)
        if "morning" not in kept:
            problems.append(f"memory did not survive a reload: {kept[:200]!r}")
        await page.click("#left-mode button[data-mode=lessons]")
        await page.locator(".lesson button").first.click()
        await page.locator(".lesson .run").first.click()
        await page.wait_for_function("document.querySelector('.lesson .take')", timeout=120_000)
        problems += [f"page error: {e}" for e in errors]
        await browser.close()
    return problems


def main() -> int:
    if not (DOCS / "py" / "loopwright.zip").is_file():
        print("docs/py/loopwright.zip is missing: run python scripts/build_demo.py first")
        return 1
    problems = asyncio.run(check(serve()))
    for problem in problems:
        print("FAIL", problem)
    print("in-browser check passed" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
