"""Record the README's animated demo from the static demo (docs/), so the GIF is the real cockpit replaying a real
recorded run, like every screenshot.

    python -m http.server 8799 -d docs &      # serve the demo
    python scripts/record_gif.py              # needs: pip install playwright, Chrome, ffmpeg (and ImageMagick, optional)

Writes docs/media/demo.gif.
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile

from playwright.async_api import async_playwright

URL = os.environ.get("DEMO_URL", "http://127.0.0.1:8799/")
OUT = os.path.join(os.path.dirname(__file__), "..", "docs", "media", "demo.gif")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
SIZE = {"width": 1360, "height": 800}


async def record(folder: str) -> tuple[str, float]:
    """Returns the video file and how many seconds of page loading to cut from its start."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, args=["--no-sandbox"])
        context = await browser.new_context(viewport=SIZE, record_video_dir=folder, record_video_size=SIZE)
        page = await context.new_page()
        loop = asyncio.get_running_loop()
        began = loop.time()
        await page.add_init_script("localStorage.setItem('loopwright.theme', '\"light\"'); localStorage.setItem('loopwright.seen', 'true');"
                                   "localStorage.setItem('loopwright.speed', '2');")
        await page.goto(URL)
        await page.wait_for_selector(".node")
        await page.wait_for_timeout(700)
        cut = loop.time() - began
        await page.click("#chat-input")
        await page.type("#chat-input", "Book lunch with Maya on Friday", delay=55)
        await page.wait_for_timeout(400)
        await page.press("#chat-input", "Enter")
        # the run plays back step by step; the reply is revealed when the last step has played
        await page.wait_for_selector('.msg.agent:last-of-type .meta button:has-text("Replay")', timeout=90000)
        await page.wait_for_timeout(1200)
        await page.evaluate("document.getElementById('chat-log').scrollTop = 0")      # the reply, then the steps under it
        await page.wait_for_timeout(1800)
        await page.evaluate("document.getElementById('chat-log').scrollTop = 260")
        await page.wait_for_timeout(2200)
        video = page.video
        await context.close()
        await browser.close()
        return await video.path(), cut


def main() -> None:
    if not shutil.which("ffmpeg"):
        sys.exit("needs ffmpeg")
    folder = tempfile.mkdtemp(prefix="loopwright-gif-")
    path, cut = asyncio.run(record(folder))
    palette = os.path.join(folder, "palette.png")
    trim = ["-ss", f"{cut:.2f}"]
    filters = f"fps={os.environ.get('GIF_FPS', '8')},scale={os.environ.get('GIF_WIDTH', '1040')}:-1:flags=lanczos"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *trim, "-i", path, "-vf",
                    f"{filters},palettegen=max_colors=96:stats_mode=diff", palette], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *trim, "-i", path, "-i", palette, "-lavfi",
                    f"{filters} [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", OUT], check=True)
    if shutil.which("convert"):                    # ImageMagick keeps only what changed between frames: about 60% smaller
        subprocess.run(["convert", OUT, "-fuzz", "3%", "-layers", "Optimize", OUT], check=True)
    shutil.rmtree(folder, ignore_errors=True)
    print(f"{OUT}: {os.path.getsize(OUT) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
