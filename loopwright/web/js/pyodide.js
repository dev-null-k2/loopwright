// LOOPWRIGHT IN THIS TAB. The public page can run the real Python package right here: Pyodide (CPython compiled to
// WebAssembly) loads from its CDN, the package comes from py/loopwright.zip next to this page, and every API call the
// cockpit makes is answered in memory by the server's own request handler (loopwright/inbrowser.py).
//
// It is loaded only when someone asks for it ("Run it in this browser"); the browser caches it after that.
// Memory is kept in this browser's IndexedDB, so it survives a reload and never leaves the device.

const VERSION = "0.27.7";
const BASE = `https://cdn.jsdelivr.net/pyodide/v${VERSION}/full/`;
const HOME = "/home/pyodide/.loopwright";

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = src;
    tag.onload = resolve;
    tag.onerror = () => reject(new Error(`could not load ${src}`));
    document.head.append(tag);
  });
}

// A plain overlay while it loads: the cockpit has not drawn yet, so it cannot say anything itself.
function overlay() {
  const box = document.createElement("div");
  box.setAttribute("role", "status");
  box.style.cssText = "position:fixed;inset:0;z-index:1000;display:grid;place-items:center;background:rgba(246,247,250,.96);" +
    "font:16px/1.5 system-ui,sans-serif;color:#15233d;text-align:center;padding:24px";
  const text = document.createElement("div");
  box.append(text);
  document.body.append(box);
  return {
    say(line) { text.innerHTML = `<b style="font-size:19px">Starting Loopwright in this browser</b><br>${line}<br>` +
      '<small style="color:#4a5873">The real Python code, compiled to WebAssembly. Nothing is installed and nothing is sent anywhere.</small>'; },
    close() { box.remove(); },
  };
}

const sync = (py, load) => new Promise((resolve) => { try { py.FS.syncfs(load, () => resolve()); } catch { resolve(); } });

export async function startPython() {
  const ui = overlay();
  try {
    ui.say("Loading Python (about 10 MB, once; the browser keeps it)…");
    await loadScript(`${BASE}pyodide.js`);
    const py = await globalThis.loadPyodide({ indexURL: BASE });
    ui.say("Loading SQLite…");
    await py.loadPackage("sqlite3");
    ui.say("Loading Loopwright…");
    const zip = await fetch("py/loopwright.zip");
    if (!zip.ok) throw new Error(`py/loopwright.zip: ${zip.status}`);
    py.unpackArchive(await zip.arrayBuffer(), "zip", { extractDir: "/lib/loopwright" });
    py.FS.mkdirTree(HOME);
    let kept = true;
    try { py.FS.mount(py.FS.filesystems.IDBFS, {}, HOME); await sync(py, true); } catch { kept = false; }     // storage blocked: lasts until the tab closes
    py.runPython(`import sys\nsys.path.insert(0, "/lib/loopwright")\nfrom loopwright import inbrowser\ninbrowser.setup(${JSON.stringify(HOME)})`);
    const handle = py.pyimport("loopwright.inbrowser").handle;
    ui.close();
    let saving = 0;
    return {
      version: VERSION, kept,
      async fetch(path, init = {}) {
        await new Promise((resolve) => setTimeout(resolve, 30));     // let the page show "Working..." before Python takes the thread
        const url = new URL(String(path).replace(/^\//, ""), "http://localhost/");
        const out = JSON.parse(handle(init.method || "GET", url.pathname + url.search, typeof init.body === "string" ? init.body : ""));
        clearTimeout(saving);
        if (kept) saving = setTimeout(() => sync(py, false), 400);
        const headers = Object.fromEntries(Object.entries(out.headers).filter(([k]) => k.toLowerCase() !== "content-length"));
        return new Response(out.body, { status: out.status, headers });
      },
    };
  } catch (error) {
    ui.close();
    const last = String(error.message || error).trim().split("\n").filter((line) => line.trim()).filter((line) => !line.startsWith(" ")).slice(-1)[0];
    throw new Error(last || "unknown error");             // a Python traceback: its last line says what went wrong
  }
}
