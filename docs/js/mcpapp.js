// AN MCP APP HOST: draw the interface an MCP tool names (MCP Apps, 2026-01-26).
//
// A tool from an MCP server may come with a page of HTML (a ui:// resource). After such a call the turn records an
// mcp.app step with the call's arguments and result; here that page is drawn in a sandboxed frame and spoken to over
// postMessage, the way an AI app hosts it:
//
//   page -> host   ui/initialize                 host answers with its name, its version and the theme
//   page -> host   ui/notifications/initialized  host sends tool-input (the arguments), then tool-result
//   page -> host   ui/notifications/size-changed the frame grows to fit
//   page -> host   ui/open-link                  opened in a new tab, after you say yes
//   anything else                                refused: this host does not let a page call tools or post messages
//
// The frame has its own opaque origin (sandbox="allow-scripts", no allow-same-origin), so the page cannot reach this
// cockpit or its cookies, and a Content-Security-Policy written into the page shuts off the network.

import { api } from "./api.js";
import { h } from "./util.js";

const CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; " +
            "media-src data: blob:; font-src data:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'";

function withPolicy(html) {
  const meta = `<meta http-equiv="Content-Security-Policy" content="${CSP}">`;
  return /<head[^>]*>/i.test(html) ? html.replace(/<head[^>]*>/i, (m) => `${m}${meta}`) : `${meta}${html}`;
}

export function mcpApp(data) {
  const box = h("div", { class: "mcp-app" });
  const status = h("p", { class: "hint" }, `${data.tool} on ${data.server} comes with an interface (${data.uri}). It runs in a sandboxed frame with no network.`);
  const open = h("button", { onclick: () => draw() }, "Show the interface");
  box.append(status, open);

  async function draw() {
    open.disabled = true;
    let page;
    try { page = await api.mcpApp(data.server, data.uri); } catch (error) { status.textContent = `Could not load it: ${error.message}`; open.disabled = false; return; }
    if (page.error) { status.textContent = page.error; open.disabled = false; return; }
    const frame = h("iframe", { sandbox: "allow-scripts", title: `${data.tool} interface`, referrerpolicy: "no-referrer",
                                style: "width:100%;height:520px;border:1px solid var(--line);border-radius:var(--r);background:#fff" });
    const reply = (id, payload) => frame.contentWindow?.postMessage({ jsonrpc: "2.0", id, ...payload }, "*");
    const tell = (method, params) => frame.contentWindow?.postMessage({ jsonrpc: "2.0", method, params }, "*");
    const listener = (ev) => {
      if (!frame.isConnected) { window.removeEventListener("message", listener); return; }
      if (ev.source !== frame.contentWindow || !ev.data || ev.data.jsonrpc !== "2.0") return;
      const m = ev.data;
      if (m.method === "ui/initialize") {
        reply(m.id, { result: { protocolVersion: "2026-01-26", hostInfo: { name: "loopwright", version: "cockpit" }, hostCapabilities: { openLinks: {} },
          hostContext: { theme: document.documentElement.dataset.theme === "dark" ? "dark" : "light", displayMode: "inline" } } });
      } else if (m.method === "ui/notifications/initialized") {
        tell("ui/notifications/tool-input", { arguments: data.arguments || {} });
        tell("ui/notifications/tool-result", data.result || {});
      } else if (m.method === "ui/notifications/size-changed") {
        const height = Number(m.params?.height);
        if (height > 0) frame.style.height = `${Math.min(Math.max(height, 160), 1400)}px`;
      } else if (m.method === "ui/open-link" && m.id != null) {
        const url = String(m.params?.url || "");
        const ok = /^https?:\/\//.test(url) && confirm(`The interface wants to open ${url}. Open it?`);
        if (ok) window.open(url, "_blank", "noopener");
        reply(m.id, ok ? { result: {} } : { error: { code: -32000, message: "declined" } });
      } else if (m.id != null && m.method) {
        reply(m.id, { error: { code: -32601, message: `this host does not allow ${m.method}` } });
      }
    };
    window.addEventListener("message", listener);
    frame.srcdoc = withPolicy(page.html);
    status.textContent = `${data.tool}'s interface, from ${data.server}. Sandboxed: no network, no access to this page.`;
    open.remove();
    box.append(frame);
  }
  return box;
}
