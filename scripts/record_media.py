"""Make the README's moving pictures from the static demo (docs/), so each one is the real cockpit and a real
recorded run, like every screenshot.

    python -m http.server 8799 -d docs &      # serve the demo
    python scripts/record_media.py board      # docs/media/board-light.svg and board-dark.svg
    python scripts/record_media.py clips      # docs/media/clip-*.gif (also needs ffmpeg; one clip runs a live agent)

board: the cockpit's own architecture drawing, copied out of the page with its styles, plus a CSS animation that
lights the boxes in the order one recorded turn lit them, with that step's title underneath. An SVG, so it is sharp
at any size, a few hundred KB, and plays inside GitHub's README (which allows CSS animation in an image, not script).

clips: three short GIFs of the cockpit doing one thing each: the Python workbench drawing a chart, a file edit with
its diff and Undo, and a prompt injection being fenced.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from loopwright.events import STAGES  # noqa: E402

URL = os.environ.get("DEMO_URL", "http://127.0.0.1:8799/")
MEDIA = ROOT / "docs" / "media"
FONTS = ROOT / "loopwright" / "web" / "fonts"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
RUN = "What's 18% of 2450, and save that as a note"   # the turn the board plays

# The cockpit's colours (loopwright/web/app.css), per theme.
THEMES = {
    "light": {"panel": "#ffffff", "line": "#c9d1dc", "ink": "#15233d", "ink3": "#5d6b84", "on_text": "#ffffff",
              "on_sub": "rgba(255,255,255,.82)", "bg": "#eef1f5", "tint": 13,
              "pillar": {"gateway": "#51607a", "harness": "#b96a00", "loop": "#2456d6", "memory": "#12805a",
                         "safety": "#c0342c", "ops": "#6a48c2"}},
    "dark": {"panel": "#152343", "line": "#2c3d63", "ink": "#e9eef8", "ink3": "#7686a3", "on_text": "#0a1226",
             "on_sub": "rgba(10,18,38,.75)", "bg": "#0e1830", "tint": 18,
             "pillar": {"gateway": "#9aa9c4", "harness": "#f0a53a", "loop": "#7fa6ff", "memory": "#4fd0a0",
                        "safety": "#ff7d73", "ops": "#b39bff"}},
}
STEP_S, HOLD_S = 0.95, 3.0        # seconds a step stays lit; seconds the finished board rests before it starts over

# Copied off every element: what the stylesheet decided, written onto the element itself.
CLEAR_BOARD = "document.querySelectorAll('svg.map-simple .node').forEach((n) => n.classList.remove('on', 'seen', 'with', 'unused'))"
COPY_STYLES = """(() => {
  const svg = document.querySelector('svg.map-simple').cloneNode(true);
  const live = document.querySelector('svg.map-simple');
  const shape = ['fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-opacity', 'stroke-linecap',
                 'stroke-linejoin', 'opacity', 'marker-end', 'marker-start'];
  const words = ['fill', 'opacity', 'font-family', 'font-size', 'font-weight', 'letter-spacing', 'text-anchor', 'dominant-baseline'];
  const keep = (p, v) => v && !(p.startsWith('marker') && v === 'none') && !(p === 'opacity' && v === '1')
                         && !(p.endsWith('-opacity') && v === '1') && !(p === 'stroke-dasharray' && v === 'none')
                         && !(p === 'letter-spacing' && v === 'normal');
  const a = [...live.querySelectorAll('*')], b = [...svg.querySelectorAll('*')];
  const fonts = new Set();
  a.forEach((el, i) => {
    const cs = getComputedStyle(el), copy = b[i];
    if (cs.display === 'none' || cs.visibility === 'hidden') { copy.setAttribute('data-drop', '1'); return; }
    const props = el.tagName === 'text' || el.tagName === 'tspan' ? words : el.tagName === 'g' ? ['opacity'] : shape;
    const style = props.map((p) => [p, cs.getPropertyValue(p)]).filter(([p, v]) => keep(p, v)).map(([p, v]) => `${p}:${v}`).join(';');
    if (style) copy.setAttribute('style', style);
    if (el.tagName === 'text') {
      fonts.add(`${cs.fontFamily.split(',')[0].replace(/"/g, '')}|${cs.fontWeight}`);
      if (cs.textTransform === 'uppercase') copy.textContent = copy.textContent.toUpperCase();
    }
  });
  svg.querySelectorAll('[data-drop], .count, .flag').forEach((n) => n.remove());
  return { svg: svg.outerHTML, fonts: [...fonts] };
})()"""


def _font_face(families: list[str]) -> str:
    """Embed the cockpit's typeface for the weights the drawing uses, so GitHub shows the same letters."""
    files = {("Barlow", "400"): "barlow-latin-400-normal", ("Barlow", "500"): "barlow-latin-500-normal",
             ("Barlow", "600"): "barlow-latin-600-normal",
             ("Barlow Semi Condensed", "500"): "barlow-semi-condensed-latin-500-normal",
             ("Barlow Semi Condensed", "600"): "barlow-semi-condensed-latin-600-normal"}
    out = []
    for family, weight in sorted({tuple(f.split("|")) for f in families}):
        name = files.get((family, weight))
        if name:
            data = base64.b64encode((FONTS / f"{name}.woff2").read_bytes()).decode()
            out.append(f'@font-face{{font-family:"{family}";font-weight:{weight};src:url(data:font/woff2;base64,{data}) format("woff2")}}')
    return "".join(out)


def _steps(run: dict, node_of: dict[str, str]) -> list[dict]:
    """The run's events, one step per stay in a box: consecutive events in the same box are one step."""
    steps: list[dict] = [{"node": node_of["user"], "stage": "user", "titles": [f"You: {run['turn']['message']}"]}]
    for e in run["events"]:
        node = node_of.get(e["stage"])
        if not node:
            continue
        if steps and steps[-1]["node"] == node:
            steps[-1]["titles"].append(e["title"])
        else:
            steps.append({"node": node, "stage": e["stage"], "titles": [e["title"]]})
    return steps


def _caption(titles: list[str]) -> str:
    text = " · ".join(dict.fromkeys(t.split(" · ")[0] for t in titles))
    return text if len(text) <= 92 else text[:89].rstrip() + "..."


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def animate(svg: str, fonts: list[str], steps: list[dict], pillar_of: dict[str, str], names: dict[str, str], theme: str) -> str:
    t = THEMES[theme]
    total = len(steps) * STEP_S + HOLD_S
    pct = lambda s: f"{100 * s / total:.3f}%"                                         # noqa: E731
    on_windows: dict[str, list[tuple[float, float]]] = {}
    for i, step in enumerate(steps):
        on_windows.setdefault(step["node"], []).append((i * STEP_S, (i + 1) * STEP_S))
    css = [_font_face([*fonts, "Barlow|500", "Barlow Semi Condensed|600"]),
           f".lw-cap{{opacity:0;animation:lw-cap {total:.2f}s infinite}}"]
    for node, windows in on_windows.items():
        c = t["pillar"][pillar_of[node]]
        tint = f"color-mix(in srgb,{c} {t['tint']}%,{t['panel']})"
        box, text, sub = [], [], []
        first = windows[0][0]
        box.append(f"0%,{pct(max(first - 0.01, 0))}{{fill:{t['panel']};stroke:{t['line']}}}")
        text.append(f"0%,{pct(max(first - 0.01, 0))}{{fill:{t['ink']}}}")
        sub.append(f"0%,{pct(max(first - 0.01, 0))}{{fill:{t['ink3']}}}")
        for n, (start, end) in enumerate(windows):
            if n:                                   # hold the visited colour right up to the next time it lights
                box.append(f"{pct(start - 0.03)}{{fill:{tint};stroke:{c}}}")
                text.append(f"{pct(start - 0.03)}{{fill:{t['ink']}}}")
                sub.append(f"{pct(start - 0.03)}{{fill:{t['ink3']}}}")
            box.append(f"{pct(start)},{pct(end - 0.08)}{{fill:{c};stroke:{c}}}")
            text.append(f"{pct(start)},{pct(end - 0.08)}{{fill:{t['on_text']}}}")
            sub.append(f"{pct(start)},{pct(end - 0.08)}{{fill:{t['on_sub']}}}")
            box.append(f"{pct(end)}{{fill:{tint};stroke:{c}}}")
            text.append(f"{pct(end)}{{fill:{t['ink']}}}")
            sub.append(f"{pct(end)}{{fill:{t['ink3']}}}")
        box.append(f"{pct(total - 0.35)}{{fill:{tint};stroke:{c}}}100%{{fill:{t['panel']};stroke:{t['line']}}}")
        text.append(f"{pct(total - 0.35)},100%{{fill:{t['ink']}}}")
        sub.append(f"{pct(total - 0.35)},100%{{fill:{t['ink3']}}}")
        css.append(f"@keyframes lw-{node}{{{''.join(box)}}}@keyframes lw-{node}-t{{{''.join(text)}}}"
                   f"@keyframes lw-{node}-s{{{''.join(sub)}}}"
                   f'[data-id="{node}"] rect.box{{animation:lw-{node} {total:.2f}s infinite}}'
                   f'[data-id="{node}"] text:not(.sub){{animation:lw-{node}-t {total:.2f}s infinite}}'
                   f'[data-id="{node}"] text.sub{{animation:lw-{node}-s {total:.2f}s infinite}}')
    # one caption per step, each shown only during its own second
    w = 944
    captions = []
    for i, step in enumerate(steps):
        c = t["pillar"][pillar_of[step["node"]]]
        start, end = i * STEP_S, (i + 1) * STEP_S
        css.append(f"@keyframes lw-c{i}{{0%,{pct(max(start - 0.01, 0))}{{opacity:0}}{pct(start)},{pct(end - 0.02)}{{opacity:1}}"
                   f"{pct(end)},100%{{opacity:0}}}}.lw-c{i}{{animation:lw-c{i} {total:.2f}s infinite}}")
        captions.append(
            f'<g class="lw-cap lw-c{i}"><rect x="24" y="598" width="10" height="34" rx="3" fill="{c}"/>'
            f'<text x="46" y="611" fill="{c}" style="font:600 14px \'Barlow Semi Condensed\',Barlow,system-ui,sans-serif;'
            f'letter-spacing:.04em">{i + 1:02d} / {len(steps):02d} · {_esc(names[step["stage"]]).upper()}</text>'
            f'<text x="46" y="630" fill="{t["ink"]}" style="font:500 16px Barlow,system-ui,sans-serif">{_esc(_caption(step["titles"]))}</text></g>')
    end_at = len(steps) * STEP_S
    css.append(f"@keyframes lw-done{{0%,{pct(end_at - 0.01)}{{opacity:0}}{pct(end_at)},{pct(total - 0.3)}{{opacity:1}}100%{{opacity:0}}}}"
               f".lw-done{{opacity:0;animation:lw-done {total:.2f}s infinite}}")
    captions.append(f'<g class="lw-done"><rect x="24" y="598" width="10" height="34" rx="3" fill="{t["pillar"]["ops"]}"/>'
                    f'<text x="46" y="611" fill="{t["pillar"]["ops"]}" style="font:600 14px \'Barlow Semi Condensed\',Barlow,system-ui,sans-serif;letter-spacing:.04em">'
                    f'ONE TURN, {len(steps)} STEPS · EVERY ONE AN EVENT</text>'
                    f'<text x="46" y="630" fill="{t["ink"]}" style="font:500 16px Barlow,system-ui,sans-serif">'
                    f'&#8220;{_esc(RUN)}&#8221;: a recorded run, played back on the architecture</text></g>')
    # drop what only the live page needs: counters, flags, hidden things, interaction
    svg = re.sub(r'url\((?:&quot;|")?[^)#"&]*#([\w-]+)(?:&quot;|")?\)', r"url(#\1)", svg)       # markers: this file's own
    svg = re.sub(r'\s(role|tabindex|aria-[\w-]+)="[^"]*"', "", svg)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} 650" width="{w}" height="650" role="img" '
            f'aria-label="The Loopwright architecture, lighting up box by box as one recorded turn runs: {_esc(RUN)}">'
            f'<title>One recorded Loopwright turn on its architecture</title><style>{"".join(css)}</style>'
            f'<rect width="{w}" height="650" rx="14" fill="{t["bg"]}"/>')
    inner = re.sub(r"^<svg[^>]*>|</svg>$", "", svg.strip())
    return (head + f'<g transform="translate(0 4)">{inner}</g>'
            + f'<line x1="24" x2="{w - 24}" y1="586" y2="586" stroke="{t["line"]}" stroke-width="1"/>'
            + "".join(captions) + "</svg>")


async def board() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, args=["--no-sandbox"])
        for theme in ("light", "dark"):
            page = await browser.new_page(viewport={"width": 1440, "height": 900})
            await page.add_init_script(f"localStorage.setItem('loopwright.theme', '\"{theme}\"'); localStorage.setItem('loopwright.seen', 'true');")
            await page.goto(URL)
            await page.wait_for_selector("svg.map-simple .node")
            await page.wait_for_timeout(800)
            await page.evaluate(CLEAR_BOARD)            # the drawing at rest: nothing lit, nothing greyed out
            await page.wait_for_timeout(600)
            got = await page.evaluate(COPY_STYLES)
            nodes = await page.evaluate("async () => (await import('./js/board.js')).MAPS.simple.nodes.map((n) => [n.id, n.stages, n.pillar])")
            await page.close()
            node_of = {s: n for n, stages, _ in nodes for s in stages}
            pillar_of = {n: pillar for n, _, pillar in nodes}             # the box's colour on the cockpit's own drawing
            data = json.loads((ROOT / "docs" / "demo" / "data.json").read_text(encoding="utf-8"))
            run = next(r for r in data["runs"] if r["turn"]["message"] == RUN)
            steps = _steps(run, node_of)
            out = animate(got["svg"], got["fonts"], steps, pillar_of, {k: v[0] for k, v in STAGES.items()}, theme)
            (MEDIA / f"board-{theme}.svg").write_text(out, encoding="utf-8")
            print(f"board-{theme}.svg: {len(steps)} steps, {len(out) / 1000:.0f} KB")
        await browser.close()


# ------------------------------------------------------------------ clips
# The clips are portraits: a 400-pixel window that follows the action, on the chat or on the step panel.
COLUMN = {"chat": 0, "details": 800}
CLIP_W = 400


async def _video(page_url: str, script, size: dict, theme: str = "light") -> tuple[str, float, str, list]:
    folder = tempfile.mkdtemp(prefix="loopwright-clip-")
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, args=["--no-sandbox"])
        context = await browser.new_context(viewport=size, record_video_dir=folder, record_video_size=size)
        page = await context.new_page()
        page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
        loop = asyncio.get_running_loop()
        began = loop.time()
        await page.add_init_script(f"localStorage.setItem('loopwright.theme', '\"{theme}\"'); localStorage.setItem('loopwright.seen', 'true');"
                                   "localStorage.setItem('loopwright.speed', '2');")
        await page.goto(page_url)
        await page.wait_for_selector(".node")
        await page.wait_for_timeout(500)
        cut = loop.time() - began
        marks: list[tuple[float, str]] = [(0.0, "chat")]
        page.mark = lambda where: marks.append((loop.time() - began - cut, where))
        await script(page)
        video = page.video
        await context.close()
        await browser.close()
        return await video.path(), cut, folder, marks


def _gif(video: str, cut: float, out: Path, marks: list, fps: int = 9) -> None:
    folder = os.path.dirname(video)
    palette = os.path.join(folder, "palette.png")
    x = str(COLUMN[marks[-1][1]])                       # a crop that moves: if(t < next mark, this column, ...)
    for at, where in reversed(marks[:-1]):
        nxt = marks[marks.index((at, where)) + 1][0]
        x = f"if(lt(t\\,{nxt:.2f})\\,{COLUMN[where]}\\,{x})"
    filters = f"crop={CLIP_W}:720:{x}:0,fps={fps}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{cut:.2f}", "-i", video, "-vf",
                    f"{filters},palettegen=max_colors=80:stats_mode=diff", palette], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{cut:.2f}", "-i", video, "-i", palette, "-lavfi",
                    f"{filters} [x]; [x][1:v] paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", str(out)], check=True)
    if shutil.which("convert"):
        subprocess.run(["convert", str(out), "-fuzz", "3%", "-layers", "Optimize", str(out)], check=True)
    print(f"{out.name}: {out.stat().st_size / 1e6:.2f} MB")


async def _type(page, text: str) -> None:
    await page.click("#chat-input")
    await page.type("#chat-input", text, delay=38)
    await page.wait_for_timeout(250)
    await page.press("#chat-input", "Enter")


async def clips() -> None:
    if not shutil.which("ffmpeg"):
        sys.exit("needs ffmpeg")
    size = {"width": 1200, "height": 720}

    async def workbench(page):          # a recorded run: the workbench reads a CSV, totals it, draws a chart
        await _type(page, "Analyse sales.csv by region")
        await page.wait_for_selector('.msg.agent:last-of-type .meta button:has-text("Replay")', timeout=90000)
        await page.wait_for_timeout(500)
        await page.wait_for_timeout(1200)
        await page.locator(".msg.agent .trail >> text=Python >> visible=true").first.click()
        await page.wait_for_timeout(300)
        page.mark("details")
        await page.wait_for_timeout(1400)
        await page.locator("img.shot").first.scroll_into_view_if_needed()
        await page.wait_for_timeout(3200)

    async def injection(page):          # a recorded run: a page with hidden instructions, fenced as untrusted
        await _type(page, "Summarise demo://poisoned-page")
        await page.wait_for_selector('.msg.agent:last-of-type .meta button:has-text("Replay")', timeout=90000)
        await page.wait_for_timeout(500)
        await page.wait_for_timeout(1600)
        await page.locator(".msg.agent .trail >> text=Fenced >> visible=true").first.click()
        await page.wait_for_timeout(300)
        page.mark("details")
        await page.wait_for_timeout(3600)

    for name, script in (("clip-workbench", workbench), ("clip-injection", injection)) if "edit" not in sys.argv else ():
        video, cut, folder, marks = await _video(URL, script, size)
        _gif(video, cut, MEDIA / f"{name}.gif", marks)
        shutil.rmtree(folder, ignore_errors=True)
    await edit_clip(size)


async def edit_clip(size: dict) -> None:
    """The edit clip needs a live agent (undo changes real files), so it starts one on a scratch project."""
    scratch = Path(tempfile.mkdtemp(prefix="loopwright-edit-"))
    project = scratch / "app"
    (project / "src").mkdir(parents=True)
    (project / "src" / "stats.py").write_text("def average(xs):\n    return sum(xs)\n", encoding="utf-8")
    (project / "AGENTS.md").write_text("Run the tests with: make check\n", encoding="utf-8")
    env = {**os.environ, "LOOPWRIGHT_HOME": str(scratch / "home"), "LOOPWRIGHT_PROVIDER": "scripted"}
    server = subprocess.Popen([sys.executable, "-m", "loopwright", "--project", str(project), "serve", "--port", "8798",
                               "--no-open"], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        import time
        import urllib.request
        for _ in range(60):
            try:
                urllib.request.urlopen("http://127.0.0.1:8798/api/health")
                break
            except OSError:
                time.sleep(0.25)

        async def edit(page):
            await _type(page, 'In src/stats.py, replace "return sum(xs)" with "return sum(xs) / len(xs)"')
            await page.wait_for_selector(".approval:has(button)", timeout=60000)
            await page.wait_for_timeout(1300)
            await page.click(".approval:has(button) button:has-text('Approve')")
            await page.wait_for_selector('.msg.agent:last-of-type .meta button:has-text("Replay")', timeout=90000)
            await page.wait_for_timeout(500)
            await page.locator(".msg.agent:last-of-type .trail >> text=src/stats.py >> visible=true").first.click()
            await page.wait_for_selector("pre.diff")
            await page.locator("pre.diff").scroll_into_view_if_needed()
            page.mark("details")
            await page.wait_for_timeout(3000)
            await page.click("#details-close")
            page.mark("chat")
            await page.wait_for_timeout(400)
            await page.click(".msg.agent:last-of-type button:has-text('Undo file changes')")
            await page.wait_for_selector(".msg.agent:last-of-type strong:has-text('Undone')")
            await page.locator(".msg.agent:last-of-type strong:has-text('Undone')").scroll_into_view_if_needed()
            await page.wait_for_timeout(2600)

        video, cut, folder, marks = await _video("http://127.0.0.1:8798/", edit, size)
        assert (project / "src" / "stats.py").read_text() == "def average(xs):\n    return sum(xs)\n", "undo did not restore"
        _gif(video, cut, MEDIA / "clip-edit.gif", marks)
        shutil.rmtree(folder, ignore_errors=True)
    finally:
        server.terminate()
        server.wait(10)
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    what = sys.argv[1:] or ["board", "clips"]
    if "board" in what:
        asyncio.run(board())
    if "clips" in what:
        asyncio.run(clips())
