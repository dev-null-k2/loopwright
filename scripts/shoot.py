"""Take the README screenshots from the static demo (docs/), so every picture
shows the real cockpit replaying a real recorded run.

    python -m http.server 8799 -d docs &      # serve the demo
    python scripts/shoot.py                   # needs: pip install playwright, and Chrome

All data on screen is the scripted model's output on invented examples.
"""

import asyncio
import os
import sys

from playwright.async_api import async_playwright

URL = os.environ.get("DEMO_URL", "http://127.0.0.1:8799/")
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "media")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, args=["--no-sandbox"])
        errors: list[str] = []

        async def page_for(theme: str):
            page = await browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "404" not in m.text else None)   # the 404 is the probe for a live server
            await page.add_init_script(f"localStorage.setItem('loopwright.theme', '\"{theme}\"'); localStorage.setItem('loopwright.seen', 'true'); localStorage.setItem('loopwright.speed', '4');")
            await page.goto(URL)
            await page.wait_for_selector(".node")
            return page

        async def ask(page, text: str, wait: int = 9000):
            await page.fill("#chat-input", text)
            await page.press("#chat-input", "Enter")
            await page.wait_for_timeout(wait)

        for theme in ("light", "dark"):
            page = await page_for(theme)
            await ask(page, "Remember that my colleague Alex (AK) prefers morning meetings", 7000)
            await ask(page, "Book a catch-up with AK on Friday")
            await page.click(".msg.agent:last-of-type .trail li.k-tool .row")              # the tool call, shown on the architecture
            await page.wait_for_timeout(700)
            await page.click("#details-close")
            await page.wait_for_timeout(300)
            await page.screenshot(path=f"{OUT}/cockpit-{theme}.png")
            if theme == "light":
                await page.click('.msg.agent:last-of-type .trail li.k-memory:has-text("Opened") .row')   # the subject AK opened, with its data
                await page.wait_for_timeout(700)
                await page.screenshot(path=f"{OUT}/cockpit-details.png")
                await page.click("#details-close")
                await page.click("#map-mode button[data-map=detailed]")
                await page.wait_for_timeout(500)
                await page.screenshot(path=f"{OUT}/cockpit-detailed.png")
                await page.click("#map-mode button[data-map=simple]")
                for view in ("sequence", "timeline"):                                         # the same run, read two more ways
                    await page.click(f"#view-mode button[data-view={view}]")
                    await page.click("#t-start")
                    for _ in range(12 if view == "sequence" else 30):
                        await page.click("#t-next")
                    await page.wait_for_timeout(500)
                    await page.screenshot(path=f"{OUT}/cockpit-{view}.png")
                await page.click("#view-mode button[data-view=map]")
            await page.close()

        # a foldable opened flat: the chat and the architecture side by side
        fold = await browser.new_page(viewport={"width": 884, "height": 940}, device_scale_factor=1.5)
        fold.on("pageerror", lambda e: errors.append(str(e)))
        await fold.add_init_script("localStorage.setItem('loopwright.theme', '\"light\"'); localStorage.setItem('loopwright.seen', 'true'); localStorage.setItem('loopwright.speed', '4');")
        await fold.goto(URL)
        await fold.wait_for_selector(".node")
        await ask(fold, "Book lunch with Maya on Friday")
        await fold.screenshot(path=f"{OUT}/fold.png")
        await fold.close()

        # a phone: the same page, one pane at a time
        phone = await browser.new_context(viewport={"width": 390, "height": 800}, device_scale_factor=2, is_mobile=True, has_touch=True)
        page = await phone.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.add_init_script("localStorage.setItem('loopwright.theme', '\"light\"'); localStorage.setItem('loopwright.seen', 'true'); localStorage.setItem('loopwright.speed', '4');")
        await page.goto(URL)
        await page.wait_for_selector("#chat-input")
        await ask(page, "What's 18% of 2450, and save that as a note")
        await page.screenshot(path=f"{OUT}/phone-chat.png")
        await page.click(".trail li.k-tool .row")
        await page.wait_for_timeout(700)
        await page.screenshot(path=f"{OUT}/phone-steps.png")
        await page.click("#pane-switch button[data-pane=board]")
        await page.wait_for_timeout(900)
        await page.screenshot(path=f"{OUT}/phone-board.png")
        await page.click("#pane-switch button[data-pane=chat]")
        await page.click("#connection")                                                   # how the public page becomes the screen for your own agent
        await page.wait_for_timeout(400)
        await page.screenshot(path=f"{OUT}/phone-connect.png")
        await phone.close()

        page = await page_for("light")
        await page.click("#left-mode button[data-mode=lessons]")
        await page.click('.lesson > button:has-text("A prompt injection, defended")')      # by title: numbers move when a lesson is added
        await page.click(".lesson.open .run")
        await page.wait_for_timeout(9000)
        await page.click(".lesson.open ol li:first-child button")
        await page.wait_for_timeout(700)
        await page.screenshot(path=f"{OUT}/lesson-injection.png")
        for title, watch, name in (("A browser agent", 3, "lesson-browser"), ("A workflow: the code decides", 1, "lesson-workflow")):
            await page.click("#left-mode button[data-mode=lessons]")
            await page.click(f'.lesson > button:has-text("{title}")')
            await page.click(".lesson.open .run")
            await page.wait_for_timeout(11000)
            await page.click(f".lesson.open ol li:nth-child({watch}) button")
            await page.wait_for_timeout(900)
            await page.evaluate("document.getElementById('inspector').scrollTop = 330")     # bring the picture into view
            await page.wait_for_timeout(300)
            await page.screenshot(path=f"{OUT}/{name}.png")
            await page.click(f'.lesson > button:has-text("{title}")')
        for tab, name in (("evals", "evals"), ("evals/compare", "compare"), ("automations/workflows", "automations"),
                          ("learn/retrieval-gate", "learn"), ("memory", "memory"), ("tools", "tools")):
            await page.goto(URL + "#" + tab)
            await page.wait_for_timeout(900)
            await page.screenshot(path=f"{OUT}/{name}.png")
        await page.goto(URL + "#memory")                                                  # one subject's page
        await page.wait_for_timeout(700)
        await page.click('button.subject:has-text("Alex")')
        await page.wait_for_timeout(700)
        await page.evaluate("document.querySelector('.page').scrollTop = 520")
        await page.wait_for_timeout(300)
        await page.screenshot(path=f"{OUT}/memory-subject.png")
        await page.goto(URL + "#memory/:skills")                                          # a skill the agent wrote, waiting
        await page.wait_for_timeout(900)
        await page.evaluate("document.getElementById('view-memory').scrollTop = 330")
        await page.wait_for_timeout(300)
        await page.screenshot(path=f"{OUT}/memory-skills.png")
        await page.goto(URL + "#memory/:import")                                          # an import, previewed
        await page.wait_for_timeout(700)
        await page.click('button:has-text("Show the recorded example")')
        await page.wait_for_timeout(700)
        await page.evaluate("document.getElementById('view-memory').scrollTop = 330")
        await page.wait_for_timeout(300)
        await page.screenshot(path=f"{OUT}/memory-import.png")
        tour = await browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.5)   # a first visit
        tour.on("pageerror", lambda e: errors.append(str(e)))
        await tour.add_init_script("localStorage.setItem('loopwright.theme', '\"light\"'); localStorage.setItem('loopwright.speed', '4');")
        await tour.goto(URL)
        await tour.wait_for_selector(".tour-card")
        await tour.click(".tour-card button.primary")                                   # Start the tour
        await tour.wait_for_timeout(2500)
        await tour.click(".tour-card button.primary")                                   # Every step, explained
        await tour.wait_for_timeout(1200)
        await tour.screenshot(path=f"{OUT}/tour.png")
        await tour.close()
        await browser.close()
        if errors:
            sys.exit("page errors: " + "; ".join(errors))
        print("screenshots written to docs/media")


asyncio.run(main())
