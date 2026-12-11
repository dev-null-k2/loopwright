"""Sharing a run: one self-contained HTML page with a player and a GIF encoder inside it."""

import base64
import json
import re
import shutil
import subprocess

import pytest

from loopwright import cli, share
from loopwright.config import PACKAGE_DIR
from loopwright.events import read_trace

WEB = PACKAGE_DIR / "web"


def _run(agent, opts, message="What's 18% of 2450, and save that as a note"):
    result = agent.run_turn(message, options=opts)
    return result, read_trace(result.trace_path)


def _embedded(html):
    found = re.search(r'<script type="application/json" id="run">(.*?)</script>', html, re.S)
    return json.loads(found.group(1))


def test_the_page_holds_the_run_and_nothing_from_the_network(agent, opts):
    result, trace = _run(agent, opts)
    html = share.render(trace, agent.home)
    run = _embedded(html)
    assert run["turn"]["turn_id"] == result.turn_id and run["end"]["reply"] == result.reply
    assert len(run["events"]) == len(trace["events"]) and set(run["stages"]) >= {"model", "tools", "toolgate"}
    assert all("prompt" not in e["data"] for e in run["events"])           # the inspector's prompt copies are left out
    assert str(agent.home) not in html                                     # and so is the path to your home folder
    loads = re.findall(r'(?:src|href)="([^"#]+)"', html)
    assert loads == ["https://github.com/dev-null-k2/loopwright"], loads   # one link out, nothing loaded


def test_text_in_a_run_cannot_close_the_script_that_holds_it(agent, opts):
    _, trace = _run(agent, opts)
    trace["turn"]["message"] = 'look </script><script>alert("x")</script> <!-- here'
    html = share.render(trace)
    assert html.count("</script>") == 3                                    # the encoder, the run, the player: no more
    assert _embedded(html)["turn"]["message"] == trace["turn"]["message"]


def test_the_share_drawing_is_the_cockpits_simple_drawing():
    """share.html carries its own copy of the simple board (it may not import anything). Keep the two the same."""
    def nodes(text):
        return {m.group(1): m.group(2) for m in re.finditer(r'\{ id: "(\w+)", .*?stages: \[([^\]]*)\]', text)}
    board = (WEB / "js" / "board.js").read_text(encoding="utf-8")
    page = (WEB / "share.html").read_text(encoding="utf-8")
    simple = board[board.index("const SIMPLE_NODES"):board.index("const SIMPLE_ZONES")]
    assert nodes(simple) and nodes(simple) == nodes(page[page.index("const NODES"):page.index("const ZONES")])


def _decode_gif(data):
    """A GIF decoder small enough to trust: the header, the palette, then each frame's LZW codes."""
    assert data[:6] == b"GIF89a"
    width, height, packed = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little"), data[10]
    size = 2 << (packed & 7)
    palette = [tuple(data[13 + 3 * i:16 + 3 * i]) for i in range(size)]
    at, canvas, frames = 13 + 3 * size, [[None] * width for _ in range(height)], []
    while data[at] != 0x3B:
        if data[at] == 0x21:                                   # an extension: skip its sub-blocks
            at += 2
            while data[at]:
                at += data[at] + 1
            at += 1
            continue
        assert data[at] == 0x2C
        x0, y0, w, h = (int.from_bytes(data[at + 1 + 2 * i:at + 3 + 2 * i], "little") for i in range(4))
        at += 10
        minimum = data[at]
        at += 1
        stream = b""
        while data[at]:
            stream += data[at + 1:at + 1 + data[at]]
            at += data[at] + 1
        at += 1
        clear, end = 1 << minimum, (1 << minimum) + 1
        codes, bits, acc, n, size_ = [], 0, 0, 0, minimum + 1
        table, prev, out = None, None, []
        for byte in stream:
            acc |= byte << bits
            bits += 8
            while bits >= size_:
                code = acc & ((1 << size_) - 1)
                acc >>= size_
                bits -= size_
                codes.append(code)
                if code == clear:
                    table, prev, size_ = {i: [i] for i in range(clear)}, None, minimum + 1
                    n = end + 1
                    continue
                if code == end:
                    break
                entry = table[code] if code in table else table[prev] + [table[prev][0]]
                out.extend(entry)
                if prev is not None:
                    table[n] = table[prev] + [entry[0]]
                    n += 1
                    if n == 1 << size_ and size_ < 12:
                        size_ += 1
                prev = code
        assert len(out) == w * h
        for i, index in enumerate(out):
            canvas[y0 + i // w][x0 + i % w] = palette[index]
        frames.append([row[:] for row in canvas])
    return width, height, frames


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's encoder")
def test_the_gif_the_page_makes_decodes_to_the_frames_it_was_given(tmp_path):
    """The encoder inside share.html, run in node on two known frames; a decoder written here reads them back."""
    page = (WEB / "share.html").read_text(encoding="utf-8")
    encoder = re.search(r'<script id="gif-encoder">(.*?)</script>', page, re.S).group(1)
    driver = encoder + """
const W = 37, H = 23, frame = (paint) => { const d = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { const [r, g, b] = paint(x, y); d.set([r, g, b, 255], (y * W + x) * 4); }
  return { data: d, delay: 50 }; };
const first = frame((x, y) => (x < 18 ? [21, 35, 61] : [255, 255, 255]));
const second = frame((x, y) => (x < 18 ? [21, 35, 61] : y > 10 && x > 25 ? [36, 86, 214] : [255, 255, 255]));
process.stdout.write(Buffer.from(encodeGIF([first, second], W, H)).toString("base64"));
"""
    (tmp_path / "enc.js").write_text(driver, encoding="utf-8")
    data = base64.b64decode(subprocess.run(["node", str(tmp_path / "enc.js")], capture_output=True, text=True, check=True).stdout)
    width, height, frames = _decode_gif(data)
    assert (width, height, len(frames)) == (37, 23, 2)
    assert frames[0][5][3] == (21, 35, 61) and frames[0][5][30] == (255, 255, 255)
    assert frames[1][15][30] == (36, 86, 214) and frames[1][2][30] == (255, 255, 255) and frames[1][15][3] == (21, 35, 61)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_encoder_survives_a_long_run_that_fills_the_lzw_table(tmp_path):
    """Noise never repeats, so the 4,096-code table fills and is cleared again mid-frame: the hard path in LZW."""
    page = (WEB / "share.html").read_text(encoding="utf-8")
    encoder = re.search(r'<script id="gif-encoder">(.*?)</script>', page, re.S).group(1)
    driver = encoder + """
let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
const W = 160, H = 120, d = new Uint8ClampedArray(W * H * 4);
for (let i = 0; i < W * H; i++) d.set([[0, 51, 102, 153, 204, 255][Math.floor(rnd() * 6)], 0, 255, 255], i * 4);
process.stdout.write(Buffer.from(encodeGIF([{ data: d, delay: 10 }], W, H)).toString("base64"));
"""
    (tmp_path / "noise.js").write_text(driver, encoding="utf-8")
    data = base64.b64decode(subprocess.run(["node", str(tmp_path / "noise.js")], capture_output=True, text=True, check=True).stdout)
    _, _, frames = _decode_gif(data)
    assert len(frames) == 1 and all(pixel[1] == 0 and pixel[2] == 255 for row in frames[0] for pixel in row)


def test_loopwright_share_writes_the_page(agent, opts, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOOPWRIGHT_HOME", str(agent.home))
    result, _ = _run(agent, opts)
    out = tmp_path / "shared.html"
    assert cli.main(["share", "last", "--out", str(out)]) == 0
    assert _embedded(out.read_text(encoding="utf-8"))["turn"]["turn_id"] == result.turn_id
    assert "read it before you post it" in capsys.readouterr().out
    assert cli.main(["share", "no-such-turn"]) == 1


def test_the_cockpit_serves_the_page_as_a_download_and_its_template(server):
    app, call, chat = server
    events, done = chat("What's 18% of 2450?")
    status, html = call(f"/api/share/{done['turn_id']}")
    assert status == 200 and _embedded(html)["end"]["reply"] == done["reply"]
    assert call("/api/share/nope")[0] == 404
    status, template = call("/share.html")                   # the cockpit builds its Share page from the same template
    assert status == 200 and template.count(share.MARKER) == 1
