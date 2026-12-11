// The frame around the views: panes you can resize, the Lab drawer, and sheets.
//
//   resizable(gutter, ...)   drag the strip between two panes, or use the arrow keys on it.
//                            Double-click puts the default width back; the width you chose
//                            is remembered in this browser.
//   drawer(panel, ...)       a panel that slides over the page (the Lab), closed by Esc,
//                            the scrim behind it, or its own button.
//   sheet(title, body)       a small dialog; on a phone it rises from the bottom.

import { h, put } from "./util.js";

const remember = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(`loopwright.${key}`)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(`loopwright.${key}`, JSON.stringify(value)); } catch { /* private mode */ } },
};

// `side` is which edge of the container the pane is on: "left" panes grow to the right, "right" panes to the left.
export function resizable(gutter, { container, variable, key, side = "left", min = 240, max = 0.5, step = 24, onToggle = null }) {
  const bounds = () => {
    const width = container.getBoundingClientRect().width;
    return [min, Math.max(min, Math.round(width * max))];
  };
  const clamp = (px) => { const [lo, hi] = bounds(); return Math.min(hi, Math.max(lo, Math.round(px))); };
  const current = () => {
    const pane = side === "left" ? gutter.previousElementSibling : gutter.nextElementSibling;
    return pane ? pane.getBoundingClientRect().width : min;
  };
  const apply = (px, save = true) => {
    container.style.setProperty(variable, `${clamp(px)}px`);
    gutter.setAttribute("aria-valuenow", String(clamp(px)));
    if (save) remember.set(key, clamp(px));
  };
  const saved = remember.get(key, null);
  if (saved) container.style.setProperty(variable, `${saved}px`);
  gutter.setAttribute("aria-valuemin", String(min));

  gutter.addEventListener("pointerdown", (e) => {
    if (onToggle && container.classList.contains("left-collapsed")) return;
    e.preventDefault();
    gutter.setPointerCapture(e.pointerId);
    gutter.classList.add("dragging");
    document.body.classList.add("resizing");
    const box = container.getBoundingClientRect();
    const move = (ev) => apply(side === "left" ? ev.clientX - box.left : box.right - ev.clientX, false);
    const up = () => {
      gutter.classList.remove("dragging");
      document.body.classList.remove("resizing");
      gutter.removeEventListener("pointermove", move);
      gutter.removeEventListener("pointerup", up);
      gutter.removeEventListener("pointercancel", up);
      remember.set(key, clamp(current()));
      window.dispatchEvent(new Event("resize"));
    };
    gutter.addEventListener("pointermove", move);
    gutter.addEventListener("pointerup", up);
    gutter.addEventListener("pointercancel", up);
  });
  gutter.addEventListener("dblclick", () => {
    container.style.removeProperty(variable);
    remember.set(key, null);
    window.dispatchEvent(new Event("resize"));
  });
  gutter.addEventListener("keydown", (e) => {
    const grow = side === "left" ? 1 : -1;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      apply(current() + (e.key === "ArrowRight" ? step : -step) * grow);
    } else if (e.key === "Home") { e.preventDefault(); apply(bounds()[0]); }
    else if (e.key === "End") { e.preventDefault(); apply(bounds()[1]); }
    else if ((e.key === "Enter" || e.key === " ") && onToggle) { e.preventDefault(); onToggle(); }
  });
  if (onToggle) gutter.addEventListener("click", () => { if (container.classList.contains("left-collapsed")) onToggle(); });
}

export function drawer(panel, { scrim, toggle, close, onChange = () => {} }) {
  let lastFocus = null;
  const set = (open) => {
    if (open === !panel.hidden) return;
    panel.hidden = !open;
    scrim.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    if (open) { lastFocus = document.activeElement; panel.querySelector("select, input, button")?.focus(); }
    else lastFocus?.focus?.();
    onChange(open);
  };
  toggle.addEventListener("click", () => set(panel.hidden));
  close.addEventListener("click", () => set(false));
  scrim.addEventListener("click", () => set(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !panel.hidden) set(false); });
  return { open: () => set(true), close: () => set(false), get isOpen() { return !panel.hidden; } };
}

export function sheet(title, ...body) {
  const dialog = document.getElementById("sheet");
  put(document.getElementById("sheet-body"),
    h("div", { class: "sheet-head" }, h("h2", { id: "sheet-title" }, title), h("button", { class: "ghost", onclick: () => dialog.close() }, "Close")),
    body);
  if (!dialog.open) dialog.showModal();
  dialog.onclick = (e) => { if (e.target === dialog) dialog.close(); };      // a tap on the backdrop closes it
  return dialog;
}
