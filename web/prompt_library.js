import { CSS } from "./styles.js";
import { createJobUI } from "./jobs.js";
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { latestRequest, retainedResources, releaseMedia, sharedPoll, surfaceRegistry } from "./lifecycle.js";

const API = "/prompt_library";
const PAGE = 50;
const FILTERS = [
  ["all", "All"],
  ["favorites", "Favorites"],
  ["image", "Images"],
  ["video", "Videos"],
  ["audio", "Audio"],
  ["saved", "Saved by me"],
];
const SORTS = [
  ["latest", "Latest"],
  ["oldest", "Oldest"],
  ["added", "Recently added"],
];

const panels = new Set(); // every mounted library panel (sidebar and/or modal)
const overlays = []; // open modals, topmost last

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const { awaitJob, exportSelection, chooseImport, showImportPreview } = createJobUI({
  call, h, btn, showOverlay, downloadLink, reloadAll, notify, api, API,
});

async function call(path, { method = "GET", body, signal } = {}) {
  const res = await api.fetchApi(`${API}${path}`, {
    method,
    signal,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok) throw new Error(data?.error || `Request failed (${res.status})`);
  return data;
}

const scanObserver = sharedPoll((signal) => call('/status', { signal }));
const surfaces = surfaceRegistry();
let lastFinished = null;
function observePanel(panel) {
  panels.add(panel);
  const unsubscribe = scanObserver.subscribe((status) => {
    panel.onScan(status);
    if (!status.running && status.finished !== lastFinished) {
      lastFinished = status.finished;
      reloadAll();
    }
  }, (error) => { if (error.name !== 'AbortError') console.warn('[Prompt Library]', error); });
  return () => { unsubscribe(); panels.delete(panel); panel.dispose(); };
}
function isVisible(element) {
  return !document.hidden && (typeof element.checkVisibility === 'function'
    ? element.checkVisibility({ visibilityProperty: true })
    : typeof element.getClientRects !== 'function' || element.getClientRects().length > 0);
}
function mountSidebar(container) {
  let panel, release, saved = {};
  const update = () => {
    if (isVisible(container)) {
      if (!panel) {
        panel = createPanel({ initial: saved });
        container.append(panel.el);
        release = observePanel(panel);
        panel.reload();
      }
    } else if (panel) {
      saved = panel.snapshot();
      release(); panel.el.remove(); panel = null; release = null;
    }
  };
  const dispose = surfaces.add(container, {
    valid: () => container.isConnected,
    update,
    dispose: () => { if (panel) { release(); panel.el.remove(); panel = null; } saved = {}; },
  });
  update();
  return dispose;
}

let toastEl, toastTimer;
function notify(message, kind = "info") {
  if (!toastEl) {
    toastEl = h("div", { class: "pl-toast", role: "status", "aria-live": "polite" });
    document.body.append(toastEl);
  }
  toastEl.textContent = message;
  toastEl.dataset.kind = kind;
  toastEl.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2800);
}

async function copyText(text, what = "Copied") {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // clipboard API needs https or localhost; fall back for LAN access
    const ta = h("textarea", { style: { position: "fixed", opacity: "0" } });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let copied = false;
    try { copied = document.execCommand("copy"); } finally { ta.remove(); }
    if (!copied) throw new Error("Clipboard access failed. Select and copy the text manually.");
  }
  notify(`${what} to clipboard`);
}

function btn(label, fn, opts = {}) {
  const cls = ["pl-btn", opts.primary && "primary", opts.small && "small", opts.danger && "danger"];
  return h(
    "button",
    {
      class: cls.filter(Boolean).join(" "),
      type: "button",
      title: opts.title,
      onClick: (e) => {
        e.stopPropagation();
        Promise.resolve().then(() => fn(e)).catch((err) => { if (err.name !== "AbortError") notify(err.message || String(err), "error"); });
      },
    },
    label
  );
}

function bothText(p) {
  return p.negative ? `${p.positive}\n\nNegative prompt: ${p.negative}` : p.positive;
}

/* ------------------------------------------------------------------ */
/* Getting prompts into the workflow                                   */
/* ------------------------------------------------------------------ */

function textWidgets(node) {
  return (node.widgets || []).filter(
    (w) => typeof w.value === "string" && (w.type === "customtext" || w.type === "textarea" || w.options?.multiline)
  );
}

function pickTextWidget(node, role) {
  const ws = textWidgets(node);
  if (node.type === "PromptLibrary") return ws.find((w) => w.name === role) || ws[0];
  return ws[0];
}

function setWidgetValue(node, widget, value) {
  const graph = node.graph;
  graph?.beforeChange?.();
  try {
    widget.value = value;
    widget.callback?.(value, app.canvas, node, app.canvas?.graph_mouse, {});
  } finally {
    graph?.afterChange?.();
    graph?.setDirtyCanvas(true, true);
  }
}

function insertIntoSelected(text, role) {
  const nodes = Object.values(app.canvas?.selected_nodes || {});
  if (!nodes.length) return notify("Select a node with a text box first.", "warn");
  const choices = nodes.flatMap((node) => textWidgets(node).map((widget) => ({ node, widget })));
  if (choices.length === 1) {
    setWidgetValue(choices[0].node, choices[0].widget, text);
    return notify(`Inserted into "${choices[0].node.title}"`);
  }
  if (choices.length > 1) {
    let close;
    close = showOverlay(h("div", { class: "pl-editor" },
      h("strong", {}, `Choose a field for the ${role} prompt`),
      ...choices.map(({ node, widget }) => btn(`${node.title}: ${widget.name}`, () => {
        setWidgetValue(node, widget, text); close(); notify("Prompt inserted");
      })), btn("Cancel", () => close())), { className: "pl-narrow" });
    return;
  }
  notify("The selected node has no text box.", "warn");
}

let nodeOffset = 0;
function addTextNode(text, role) {
  const node = globalThis.LiteGraph?.createNode("CLIPTextEncode");
  if (!node) return notify("Could not find the CLIPTextEncode node.", "error");
  const va = app.canvas?.ds?.visible_area ?? app.canvas?.visible_area;
  nodeOffset = (nodeOffset + 30) % 150;
  node.pos = va
    ? [va[0] + va[2] / 2 - 200 + nodeOffset, va[1] + va[3] / 2 - 80 + nodeOffset]
    : [100 + nodeOffset, 100 + nodeOffset];
  app.graph.add(node);
  const w = pickTextWidget(node, "positive");
  if (w) setWidgetValue(node, w, text);
  if (role === "negative") node.title = "Negative prompt";
  app.graph.setDirtyCanvas(true, true);
  notify("Added a text node to the workflow");
}

function fillLibraryNode(node, p) {
  const activeGraph = app.canvas?.graph || app.graph;
  if (!node.graph || (activeGraph && activeGraph !== node.graph) || node.graph.getNodeById?.(node.id) !== node) throw new Error('The target node is no longer available.');
  const widgets = ['positive', 'negative'].map((role) => node.widgets?.find((w) => w.name === role));
  if (widgets.some((w) => !w)) throw new Error('Both prompt fields must be available.');
  node.graph.beforeChange?.();
  try {
    widgets.forEach((w, i) => {
      w.value = p[['positive', 'negative'][i]] || '';
      w.callback?.(w.value, app.canvas, node, app.canvas?.graph_mouse, {});
    });
  } finally {
    node.graph.afterChange?.();
    node.graph.setDirtyCanvas?.(true, true);
  }
  notify('Prompt loaded into the node');
}

/* ------------------------------------------------------------------ */
/* Scanning and saving                                                 */
/* ------------------------------------------------------------------ */

async function runScan({ force = false, signal } = {}) {
  await call('/scan', { method: 'POST', body: { force }, signal });
  return new Promise((resolve, reject) => {
    let unsubscribe;
    const finish = (error, value) => {
      unsubscribe?.(); signal?.removeEventListener('abort', abort);
      error ? reject(error) : resolve(value);
    };
    const abort = () => finish(Object.assign(new Error('Panel closed'), { name: 'AbortError' }));
    if (signal?.aborted) { abort(); return; }
    signal?.addEventListener('abort', abort, { once: true });
    unsubscribe = scanObserver.subscribe((status) => {
      if (!status.running) finish(null, status);
    }, (error) => finish(error));
    // Discard any status request begun before POST /scan completed.
    scanObserver.refresh();
  });
}

function reloadAll() {
  for (const p of [...panels]) {
    if (!p.el.isConnected) { p.dispose(); panels.delete(p); }
    else p.reload();
  }
}

async function saveCurrentWorkflow() {
  const { output, workflow } = await app.graphToPrompt();
  const res = await call("/save_workflow", { method: "POST", body: { prompt: output, workflow } });
  if (!res.saved) return notify("No text prompts found in the current workflow.", "warn");
  notify(res.created ? "Saved the workflow's prompt to the library" : "Updated the existing library entry");
  reloadAll();
}

/* ------------------------------------------------------------------ */
/* Modals                                                              */
/* ------------------------------------------------------------------ */

document.addEventListener(
  "keydown",
  (e) => {
    if (e.key === "Escape" && overlays.length) {
      e.stopPropagation();
      overlays.pop().close();
    }
  },
  true
);

function showOverlay(content, { className = "", onClose } = {}) {
  const previousFocus = document.activeElement;
  let closed = false;
  let mouseDownOnBackdrop = false;
  const overlay = h(
    "div",
    {
      class: "pl-overlay",
      onMousedown: (e) => (mouseDownOnBackdrop = e.target === overlay),
      onClick: (e) => {
        if (e.target === overlay && mouseDownOnBackdrop) close();
      },
    },
    h("div", { class: `pl-modal ${className}`, role: "dialog", "aria-modal": "true", "aria-label": "Prompt Library", tabindex: "-1" }, content)
  );
  const close = () => {
    if (closed) return;
    closed = true;
    const i = overlays.findIndex((o) => o.overlay === overlay);
    if (i >= 0) overlays.splice(i, 1);
    overlay.remove();
    onClose?.();
    if (previousFocus?.isConnected) previousFocus.focus?.();
  };
  overlays.push({ overlay, close });
  document.body.append(overlay);
  const modal = overlay.querySelector?.('[role="dialog"]');
  modal?.focus?.();
  overlay.addEventListener('keydown', (event) => {
    if (event.key !== 'Tab') return;
    const fields = [...(modal?.querySelectorAll('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href],[tabindex="0"]') || [])];
    const index = fields.indexOf(document.activeElement);
    if (!fields.length) { event.preventDefault(); modal?.focus(); }
    else if (event.shiftKey && index <= 0) { event.preventDefault(); fields.at(-1).focus(); }
    else if (!event.shiftKey && (index < 0 || index === fields.length - 1)) { event.preventDefault(); fields[0].focus(); }
  });
  return close;
}

function openLibrary({ targetNode = null } = {}) {
  let close;
  const panel = createPanel({ targetNode, onUse: () => close() });
  const header = h(
    "div",
    { class: "pl-modal-head" },
    h("strong", {}, targetNode ? "Choose a prompt for this node" : "Prompt library"),
    btn("Close", () => close(), { small: true })
  );
  const targetGraph = targetNode?.graph;
  const release = observePanel(panel);
  let unregister;
  close = showOverlay([header, panel.el], { className: "pl-library", onClose: () => { release(); unregister?.(); } });
  unregister = surfaces.add(panel, {
    valid: () => panel.el.isConnected && (!targetNode ||
      (targetNode.graph === targetGraph && targetGraph?.getNodeById?.(targetNode.id) === targetNode &&
       (app.canvas?.graph || app.graph) === targetGraph)),
    update: () => {},
    dispose: () => { close(); targetNode = null; },
  });
  panel.reload();
}

function openEditor(p, onSaved) {
  const title = h("input", { class: "pl-input", placeholder: "Optional title" });
  const positive = h("textarea", { class: "pl-input pl-area", rows: 6, placeholder: "Positive prompt" });
  const negative = h("textarea", { class: "pl-input pl-area", rows: 4, placeholder: "Negative prompt" });
  const tags = h("input", { class: "pl-input", placeholder: "portrait, moody, film grain" });
  const notes = h("textarea", { class: "pl-input pl-area", rows: 2, placeholder: "Notes (what it's good for, which model, ...)" });
  title.value = p?.title || "";
  positive.value = p?.positive || "";
  negative.value = p?.negative || "";
  tags.value = p?.tags || "";
  notes.value = p?.notes || "";

  const field = (label, el) => h("label", { class: "pl-field" }, h("span", { class: "pl-label" }, label), el);
  let close;
  const save = async () => {
    const body = {
      title: title.value,
      positive: positive.value,
      negative: negative.value,
      tags: tags.value,
      notes: notes.value,
    };
    if (p?.kind === "workflow") { delete body.positive; delete body.negative; }
    else if (!body.positive.trim() && !body.negative.trim()) return notify("Write a positive or negative prompt first.", "warn");
    const res = await call(p ? `/update/${p.id}` : "/save", { method: "POST", body });
    notify(p && res.id !== p.id ? "Saved an edited copy; original generation kept" : p ? "Changes saved" : "Prompt saved to the library");
    close();
    onSaved?.();
    reloadAll();
  };
  close = showOverlay(
    h(
      "div",
      { class: "pl-editor" },
      h("strong", {}, p ? "Edit prompt" : "New prompt"),
      field("Title", title),
      p?.kind === "workflow" ? null : field("Positive", positive),
      p?.kind === "workflow" ? null : field("Negative", negative),
      field("Tags (comma separated)", tags),
      field("Notes", notes),
      h("div", { class: "pl-row end" }, btn("Cancel", () => close()), btn(p ? "Save changes" : "Save prompt", save, { primary: true }))
    ),
    { className: "pl-narrow" }
  );
  (p ? positive : title).focus();
}

/* ------------------------------------------------------------------ */
/* The library panel                                                   */
/* ------------------------------------------------------------------ */

const VIEW_MODES = [["list", "List"], ["grid", "Grid"], ["tile", "Tile"]];
const VIEW_KEY = "prompt_library.viewMode";
function loadViewMode(fallback) {
  if (fallback && VIEW_MODES.some(([v]) => v === fallback)) return fallback;
  try {
    const saved = globalThis.localStorage?.getItem(VIEW_KEY);
    if (saved && VIEW_MODES.some(([v]) => v === saved)) return saved;
  } catch {}
  return "list";
}

function createPanel({ targetNode = null, onUse = null, initial = {} } = {}) {
  const lifetime = new AbortController();
  const listRequests = latestRequest(lifetime.signal);
  const galleries = retainedResources();
  const selected = new Set(initial.selected || []);
  let collection = initial.collection || "";
  let selectionFilter = "";
  let collectionItems = [];
  const state = { search: "", filter: "all", sort: "latest", view: loadViewMode(initial.view), items: [], total: 0, open: new Set(), files: {}, scanText: "" };
  for (const key of ["search", "filter", "sort"]) if (initial[key] !== undefined) state[key] = initial[key];
  let seq = 0;
  let loading = false;
  let nextOffset = 0;
  let searchTimer;
  const scheduleReload = () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { reload(); }, 250);
  };

  const searchEl = h("input", { class: "pl-input", type: "search", placeholder: "Search prompts, titles and tags" });
  const sortEl = h("select", { class: "pl-input pl-sort", title: "Sort order" }, SORTS.map(([v, l]) => h("option", { value: v }, l)));
  searchEl.value = state.search; sortEl.value = state.sort;
  const collectionEl = h("select", { class: "pl-input", "aria-label": "Collection" });
  collectionEl.addEventListener("change", () => { collection = collectionEl.value; reload(); });
  const selectionBar = h("div", { class: "pl-row" });
  const bulkAction = h("select", { class: "pl-input", "aria-label": "Bulk action" },
    ...[["collection_add","Add to collection"],["collection_remove","Remove from collection"],["tag_add","Add tags"],["tag_remove","Remove tags"],["favorite","Favorite"],["unfavorite","Unfavorite"],["export","Export selected"],["remove","Remove selected"]].map(([value,label]) => h("option", { value }, label)));
  const bulkCollection = h("select", { class: "pl-input", "aria-label": "Target collection" });
  const bulkTags = h("input", { class: "pl-input", placeholder: "Tags, separated by commas", "aria-label": "Bulk tags" });
  const adv = { model: "", lora: "", sampler: "", scheduler: "", seed: "", resolution: "", date_from: "", date_to: "" };
  if (initial.adv && typeof initial.adv === "object") {
    for (const key of Object.keys(adv)) if (typeof initial.adv[key] === "string") adv[key] = initial.adv[key];
  }
  const advFilters = () => {
    const out = {};
    for (const [k, v] of Object.entries(adv)) {
      if (!v) continue;
      if (k === "date_from" || k === "date_to") {
        const ts = Date.parse(k === "date_from" ? `${v}T00:00:00Z` : `${v}T23:59:59Z`);
        if (Number.isFinite(ts)) out[k] = ts / 1000;
      } else {
        out[k] = v;
      }
    }
    return out;
  };
  const filters = () => ({ search: state.search, flt: state.filter, collection, ...advFilters() });
  const advInputs = {};
  const filtersBtn = btn("Filters", () => { advRow.hidden = !advRow.hidden; }, { small: true });
  const updateFiltersLabel = () => {
    const count = Object.values(adv).filter(Boolean).length;
    filtersBtn.textContent = count ? `Filters (${count})` : "Filters";
  };
  const advRow = h("div", { class: "pl-row", hidden: !Object.values(adv).some(Boolean) },
    ...Object.keys(adv).map((key) => {
      const isDate = key === "date_from" || key === "date_to";
      const input = h("input", {
        class: "pl-input",
        type: isDate ? "date" : "text",
        placeholder: isDate ? undefined : key.charAt(0).toUpperCase() + key.slice(1),
        title: key === "date_from" ? "From date" : key === "date_to" ? "To date" : `Filter by ${key}`,
        "aria-label": `Filter by ${key.replace("_", " ")}`,
      });
      input.value = adv[key];
      advInputs[key] = input;
      input.addEventListener("input", () => {
        adv[key] = input.value.trim();
        updateFiltersLabel();
        scheduleReload();
      });
      return input;
    }),
    btn("Clear filters", () => {
      for (const key of Object.keys(adv)) {
        adv[key] = "";
        advInputs[key].value = "";
      }
      updateFiltersLabel();
      reload();
    }, { small: true }));
  updateFiltersLabel();
  selectionFilter = JSON.stringify(filters());
  async function applyBulk() {
    if (!selected.size) return notify("Select entries first.", "warn");
    const selection = { ids: [...selected] };
    let action = bulkAction.value;
    if (action === "export") return exportSelection(selection);
    let value = action.startsWith("collection_") ? bulkCollection.value : action.startsWith("tag_") ? bulkTags.value : action === "favorite";
    if (action === "unfavorite") action = "favorite";
    if (action === "remove" && !confirm(`Remove ${selected.size} selected entries from the library?`)) return;
    const result = await call("/bulk", { method: "POST", body: { selection, action, value } });
    selected.clear(); notify(`Updated ${result.count} entries`); reloadAll();
  }
  async function refreshCollections() {
    collectionItems = (await call("/collections", { signal: lifetime.signal })).items;
    if (lifetime.signal.aborted) return;
    if (collection && !collectionItems.some((item) => item.id === collection)) collection = "";
    collectionEl.replaceChildren(h("option", { value: "" }, "All collections"), ...collectionItems.map((item) => h("option", { value: item.id }, `${item.name} (${item.count})`)));
    collectionEl.value = collection;
    const previous = bulkCollection.value;
    bulkCollection.replaceChildren(...collectionItems.map((item) => h("option", { value: item.id }, item.name)));
    if (collectionItems.some((item) => item.id === previous)) bulkCollection.value = previous;
  }
  function renderSelection() {
    selectionBar.replaceChildren(h("span", { class: "pl-dim", "aria-live": "polite" }, `${selected.size} selected`),
      btn("Select page", () => { state.items.forEach((item) => selected.add(item.id)); render(); }),
      btn("Select all matching", async () => { const result = await call("/selection", { method: "POST", body: { filters: filters() } }); result.ids.forEach((id) => selected.add(id)); render(); }),
      selected.size === 2 ? btn("Compare selected", () => { const [a, b] = [...selected]; showCompare(a, b); }) : null,
      btn("Clear selection", () => { selected.clear(); render(); }), bulkAction, bulkCollection, bulkTags, btn("Apply", applyBulk));
  }
  const chipsEl = h("div", { class: "pl-chips" });
  const listEl = h("div", { class: "pl-list" });
  const footEl = h("div", { class: "pl-foot" });
  const scanBtn = btn("Scan outputs", (e) => doScan(e.shiftKey), {
    primary: true,
    title: "Import prompts from your outputs folder. Shift-click to re-read every file.",
  });

  searchEl.addEventListener("input", () => {
    state.search = searchEl.value.trim();
    scheduleReload();
  });
  sortEl.addEventListener("change", () => {
    state.sort = sortEl.value;
    reload();
  });

  const viewButtons = {};
  const setView = (mode) => {
    if (!VIEW_MODES.some(([v]) => v === mode)) return;
    state.view = mode;
    try { globalThis.localStorage?.setItem(VIEW_KEY, mode); } catch {}
    listEl.className = `pl-list view-${state.view}`;
    for (const [v, b] of Object.entries(viewButtons)) b.classList?.toggle?.("on", v === state.view);
  };
  const viewSwitch = h("div", { class: "pl-view-switch", role: "group", "aria-label": "View mode" },
    ...VIEW_MODES.map(([value, label]) => {
      const b = btn(label, () => setView(value), { small: true, title: `${label} view` });
      b.classList?.toggle?.("on", value === state.view);
      viewButtons[value] = b;
      return b;
    }));
  const el = h(
    "div",
    { class: "pl-root", tabindex: "-1" },
    h("div", { class: "pl-row" }, searchEl, sortEl, viewSwitch, filtersBtn),
    advRow,
    h("div", { class: "pl-row" }, collectionEl, btn("Manage collections", () => manageCollections(reloadAll))),
    chipsEl,
    selectionBar,
    h(
      "div",
      { class: "pl-row" },
      scanBtn,
      btn("Save current workflow", saveCurrentWorkflow, { title: "Save the prompt used by the workflow open on the canvas" }),
      btn("New prompt", () => openEditor(null, reload)),
      btn("Scan report", showScanReport),
      btn("Duplicates", showDuplicates),
      btn("Export matching", () => exportSelection({ filters: filters() })),
      btn("Import archive", chooseImport),
      btn("Settings and backups", showLibrarySettings)
    ),
    listEl,
    footEl
  );

  let activeIndex = -1;
  const focusCard = (index) => {
    const cards = listEl.querySelectorAll ? [...listEl.querySelectorAll(".pl-card")] : [];
    if (!cards.length) return;
    activeIndex = Math.max(0, Math.min(cards.length - 1, index));
    cards.forEach((node, i) => node.classList?.toggle?.("pl-focus", i === activeIndex));
    cards[activeIndex]?.scrollIntoView?.({ block: "nearest" });
  };
  el.addEventListener("keydown", (event) => {
    if (overlays.length || event.ctrlKey || event.metaKey || event.altKey) return;
    const tag = event.target?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (event.key === "/") {
      event.preventDefault();
      searchEl.focus?.();
    } else if (event.key === "ArrowDown" || event.key === "j") {
      event.preventDefault();
      focusCard(activeIndex + 1);
    } else if (event.key === "ArrowUp" || event.key === "k") {
      event.preventDefault();
      focusCard(activeIndex <= 0 ? 0 : activeIndex - 1);
    } else if (event.key === "Enter" && activeIndex >= 0 && state.items[activeIndex]) {
      event.preventDefault();
      const id = state.items[activeIndex].id;
      state.open.has(id) ? state.open.delete(id) : state.open.add(id);
      render();
      focusCard(activeIndex);
    } else if (event.key === "c" && activeIndex >= 0 && state.items[activeIndex]) {
      event.preventDefault();
      const item = state.items[activeIndex];
      copyText(item.positive || item.negative, "Prompt copied");
    } else if (event.key === "?") {
      event.preventDefault();
      notify("Shortcuts: / search · j/k or ↑/↓ navigate · Enter expand · c copy · Esc close modal");
    }
  });

  async function load(offset = 0, replace = false) {
    if (offset && loading) return;
    loading = true;
    const filterKey = JSON.stringify(filters());
    if (selectionFilter !== filterKey) { selected.clear(); selectionFilter = filterKey; }
    if (!offset || replace) activeIndex = -1;
    const mine = ++seq;
    const request = listRequests.next();
    const qs = new URLSearchParams({ search: state.search, filter: state.filter, sort: state.sort, collection, offset, limit: PAGE, ...advFilters() });
    let data;
    try { data = await call(`/list?${qs}`, { signal: request.signal }); } finally { request.finish(); if (mine === seq) loading = false; }
    if (mine !== seq || !request.current()) return; // a newer request replaced this one
    if (!offset) galleries.dispose(); // Data refreshes must also refresh generations and workflows.
    state.items = offset && !replace ? state.items.concat(data.items).slice(-200) : data.items;
    nextOffset = offset + data.items.length;
    state.total = data.total;
    render();
  }
  const reload = () => {
    if (lifetime.signal.aborted) return Promise.resolve();
    listRequests.dispose();
    state.files = {};
    return refreshCollections().then(() => { if (!lifetime.signal.aborted) return load(0); })
      .catch((e) => { if (e.name !== 'AbortError') notify(e.message, "error"); });
  };

  async function doScan(force) {
    scanBtn.disabled = true;
    try {
      const st = await runScan({ force, signal: lifetime.signal });
      if (st.error) notify(`Scan failed: ${st.error}`, "error");
      else notify(`${st.added || 0} new prompts. ${st.counts?.failed || 0} failed; ${st.counts?.deferred || 0} waiting. See Scan report.`);
      reloadAll();
    } finally {
      scanBtn.disabled = false;
    }
  }

  function render() {
    if (lifetime.signal.aborted) return;
    listEl.className = `pl-list view-${state.view}`;
    for (const [v, b] of Object.entries(viewButtons)) b.classList?.toggle?.("on", v === state.view);
    const visibleIds = new Set(state.items.map((item) => item.id));
    for (const id of state.open) if (!visibleIds.has(id)) state.open.delete(id);
    for (const id of Object.keys(state.files)) if (!state.open.has(Number(id))) delete state.files[id];
    galleries.prune(state.items.filter((item) => state.open.has(item.id)).map((item) => item.id));
    renderSelection();
    chipsEl.replaceChildren(
      ...FILTERS.map(([value, label]) =>
        h(
          "button",
          {
            class: `pl-chip${state.filter === value ? " on" : ""}`,
            type: "button",
            onClick: () => {
              state.filter = value;
              reload();
            },
          },
          label
        )
      )
    );
    if (!state.items.length) {
      const filtered = state.search || state.filter !== "all";
      listEl.replaceChildren(
        h(
          "div",
          { class: "pl-empty" },
          filtered
            ? "No prompts match. Clear the search or pick another filter."
            : "Your library is empty. Choose Scan outputs to import prompts from your generated files, or Save current workflow to keep the prompt you're working on."
        )
      );
    } else {
      listEl.replaceChildren(...state.items.map(card));
    }
    renderFoot();
  }

  function renderFoot() {
    footEl.replaceChildren(...[
      h("span", { class: "pl-dim" }, state.scanText || `${state.total} prompt${state.total === 1 ? "" : "s"}`),
      nextOffset > state.items.length && !state.scanText
        ? btn('Previous page', () => load(Math.max(0, nextOffset - state.items.length - PAGE), true), { small: true }) : null,
      nextOffset < state.total && !state.scanText
        ? btn("Load more", () => load(nextOffset), { small: true })
        : null
    ].filter(Boolean));
  }

  function block(label, text, role) {
    return h(
      "div",
      { class: "pl-block" },
      h(
        "div",
        { class: "pl-block-head" },
        h("span", { class: "pl-label" }, label),
        h(
          "span",
          { class: "pl-btns" },
          btn("Copy", () => copyText(text, `${label} copied`), { small: true }),
          btn("Insert", () => insertIntoSelected(text, role), { small: true, title: "Put this text into the selected node" }),
          btn("Add node", () => addTextNode(text, role), { small: true, title: "Create a new text node with this prompt" })
        )
      ),
      h("div", { class: "pl-pre" }, text)
    );
  }

  function fileList(p, box) {
    const draw = (files) => {
      if (!files.length) {
        box.replaceChildren(h("div", { class: "pl-dim" }, "No output files are linked to this prompt."));
        return;
      }
      const gone = files.filter((f) => f.missing).length;
      box.replaceChildren(
        h("div", { class: "pl-dim" }, `${files.length} file${files.length === 1 ? "" : "s"}${gone ? `, ${gone} no longer in outputs` : ""}`),
        ...files.map((f) => {
          const i = f.path.lastIndexOf("/");
          const url = api.apiURL(
            `/view?${new URLSearchParams({ filename: f.path.slice(i + 1), subfolder: i < 0 ? "" : f.path.slice(0, i), type: "output" })}`
          );
          return f.missing || !f.current_root
            ? h("div", { class: "pl-file gone" }, `${f.path}${!f.current_root ? " (previous output folder)" : ""}`)
            : h("a", { class: "pl-file", href: url, target: "_blank", rel: "noopener" }, f.path);
        }),
        null
      );
    };
    if (state.files[p.id]) return draw(state.files[p.id]);
    box.textContent = "Loading files...";
    call(`/files/${p.id}`, { signal: lifetime.signal })
      .then((d) => {
        if (lifetime.signal.aborted) return;
        if (!state.open.has(p.id)) return;
        state.files[p.id] = d.files;
        draw(d.files);
      })
      .catch(() => (box.textContent = ""));
  }

  function metaChips(p) {
    const m = p.meta || {};
    const items = [
      m.model && String(m.model).replace(/\.(safetensors|ckpt|gguf|pt)$/i, ""),
      m.size,
      m.sampler && `${m.sampler}${m.scheduler ? " / " + m.scheduler : ""}`,
      m.steps != null && `${m.steps} steps`,
      m.cfg != null && `cfg ${m.cfg}`,
      m.seed != null && `seed ${m.seed}`,
      ...(m.loras || []).map((l) => `lora ${String(l).replace(/\.safetensors$/i, "")}`),
    ].filter(Boolean);
    return items.length ? h("div", { class: "pl-tags" }, items.map((t) => h("span", { class: "pl-tag" }, t))) : null;
  }

  function card(p) {
    const open = state.open.has(p.id);
    const firstLine = (p.positive || p.negative || "Workflow snapshot").split("\n")[0];
    const placeholder = () => h("div", { class: "pl-thumb empty" },
      p.media.includes("video") ? "Video" : p.media.includes("audio") ? "Audio" : "Text");
    const thumb = p.has_thumb
      ? h("img", { class: "pl-thumb", loading: "lazy", alt: "Prompt preview",
          src: `${api.apiURL(`${API}/thumb/${p.id}`)}?v=${encodeURIComponent(p.thumb_version || p.updated_at)}`,
          onError: (event) => event.currentTarget.replaceWith(placeholder()) })
      : placeholder();
    const tags = (p.tags || "").split(",").map((t) => t.trim()).filter(Boolean);
    const badges = h(
      "div",
      { class: "pl-tags" },
      p.file_count ? h("span", { class: "pl-dim" }, `${p.available_count}/${p.file_count} files`) : null,
      tags.map((t) =>
        h(
          "button",
          {
            class: "pl-tag link",
            type: "button",
            onClick: (e) => {
              e.stopPropagation();
              searchEl.value = state.search = t;
              reload();
            },
          },
          t
        )
      )
    );

    const toggle = () => {
      open ? state.open.delete(p.id) : state.open.add(p.id);
      render();
    };
    const star = h(
      "button",
      {
        class: `pl-star${p.favorite ? " on" : ""}`,
        type: "button",
        title: p.favorite ? "Remove from favorites" : "Add to favorites",
        onClick: async (e) => {
          e.stopPropagation();
          try { await call(`/update/${p.id}`, { method: "POST", body: { favorite: !p.favorite } }); }
          catch (error) { notify(error.message, "error"); return; }
          if (state.filter === "favorites") reload();
          else {
            p.favorite = p.favorite ? 0 : 1;
            render();
          }
        },
      },
      p.favorite ? "\u2605" : "\u2606"
    );

    const quick = p.kind === "workflow" ? btn("Workflows", () => { state.open.add(p.id); render(); }, { small: true }) : targetNode
      ? btn("Use", () => { fillLibraryNode(targetNode, p); onUse?.(); }, { primary: true, small: true, title: "Fill the node with this prompt" })
      : btn("Copy", () => copyText(p.positive || p.negative, "Prompt copied"), { small: true, title: "Copy the positive prompt" });

    const head = h(
      "div",
      { class: "pl-head", onClick: toggle },
      h("input", { type: "checkbox", checked: selected.has(p.id), "aria-label": `Select ${p.title || firstLine || "workflow"}`,
        onClick: (event) => event.stopPropagation(), onChange: (event) => { event.target.checked ? selected.add(p.id) : selected.delete(p.id); renderSelection(); } }),
      thumb,
      h(
        "div",
        { class: "pl-main" },
        p.title || open ? h("div", { class: "pl-title" }, p.title || firstLine) : null,
        open ? null : h("div", { class: `pl-clamp${p.title ? " dim" : ""}` }, p.positive || p.negative),
        open ? null : badges
      ),
      h("div", { class: "pl-side" }, star, quick)
    );

    let body = null;
    if (open) {
      const filesBox = h("div", { class: "pl-files" });
      const resources = galleries.get(p.id, () => {
        const controller = new AbortController();
        const workflowsBox = h("div", { class: "pl-files" });
        const gallery = generationGallery(p.id);
        workflowList(p.id, workflowsBox, controller.signal).catch((error) => {
          if (error.name !== 'AbortError') workflowsBox.textContent = error.message;
        });
        return { workflowsBox, gallery, dispose() { controller.abort(); gallery.dispose(); } };
      });
      const workflowsBox = resources.workflowsBox;
      body = h(
        "div",
        { class: "pl-body" },
        p.positive ? block("Positive", p.positive, "positive") : null,
        p.negative ? block("Negative", p.negative, "negative") : null,
        ...(p.extra || []).map((x) => block(x.label || (x.role === "other" ? "Other text" : `Another ${x.role}`), x.text, x.role === "negative" ? "negative" : "positive")),
        ...(p.warnings || []).map((warning) => h("div", { class: "pl-notes" }, `Review: ${warning}`)),
        ...(p.stages || []).slice(1).map((stage, index) => h("div", { class: "pl-row" },
          h("span", { class: "pl-dim" }, `Stage ${index + 2}`),
          btn("Copy pair", () => copyText(bothText(stage))),
          targetNode ? btn("Use pair", () => { fillLibraryNode(targetNode, stage); onUse?.(); }) : null)),
        p.notes ? h("div", { class: "pl-notes" }, p.notes) : null,
        metaChips(p),
        badges,
        filesBox,
        workflowsBox,
        resources.gallery,
        h(
          "div",
          { class: "pl-row" },
          targetNode ? btn("Use in node", () => { fillLibraryNode(targetNode, p); onUse?.(); }, { primary: true }) : null,
          btn("Copy both", () => copyText(bothText(p), "Prompts copied"), { title: "Positive prompt followed by the negative prompt" }),
          btn("Edit", () => openEditor(p, reload)),
          p.origin === "saved" ? btn("History", () => showVersionHistory(p.id, reload)) : null,

          btn(
            "Remove",
            async () => {
              if (!confirm("Remove this prompt from the library? Your output files are not touched.")) return;
              await call(`/delete/${p.id}`, { method: "POST" });
              state.items = state.items.filter((x) => x.id !== p.id);
              state.total--;
              render();
              notify("Removed from the library");
            },
            { danger: true }
          )
        )
      );
      fileList(p, filesBox);
    }
    return h("div", { class: `pl-card${open ? " open" : ""}` }, head, body);
  }

  return {
    el,
    reload,
    snapshot: () => ({ search: state.search, filter: state.filter, sort: state.sort, view: state.view, collection, adv: { ...adv }, selected: [...selected] }),
    dispose() {
      lifetime.abort(); listRequests.dispose(); galleries.dispose(); clearTimeout(searchTimer);
      state.items = []; state.files = {}; state.open.clear(); selected.clear(); collectionItems = [];
      listEl.replaceChildren(); targetNode = null; onUse = null;
    },
    onScan(st) {
      state.scanText = st.running ? `Scanning ${st.done} of ${st.total} new or changed files...` : "";
      renderFoot();
    },
  };
}

async function showScanReport() {
  const controller = new AbortController();
  const rows = h('div', { class: 'pl-editor' });
  let offset = 0;
  const more = btn('Load more', load);
  const close = showOverlay(h('div', { class: 'pl-editor' }, h('strong', {}, 'Output scan report'), rows, more,
    btn('Close', () => close())), { className: 'pl-narrow', onClose: () => controller.abort() });
  async function load() {
    more.disabled = true;
    try {
      const data = await call(`/report?offset=${offset}&limit=50`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      rows.replaceChildren(...data.items.map((file) => h('div', { class: 'pl-pre' },
        `${file.path}: ${file.status}${file.missing ? ' (missing)' : ''}${file.error ? ' — ' + file.error : ''}`)));
      offset += data.items.length;
      more.hidden = offset >= data.total;
    } finally { more.disabled = false; }
  }
  await load();
}

function downloadLink(path, label) {
  return h("a", { class: "pl-btn small", href: api.apiURL(`${API}${path}`), download: "" }, label);
}

async function manageCollections(onChange) {
  const content = h("div", { class: "pl-editor" });
  let close;
  async function draw() {
    const { items } = await call("/collections");
    content.replaceChildren(h("strong", {}, "Collections"), ...items.map((collection) => h("div", { class: "pl-row" },
      h("span", {}, `${collection.name} (${collection.count})`), btn("Rename", async () => {
        const name = prompt("Collection name", collection.name); if (!name) return;
        await call("/collections", { method: "POST", body: { id: collection.id, name } }); await draw(); onChange();
      }), btn("Delete collection", async () => {
        if (!confirm(`Delete collection “${collection.name}”? Its prompts will remain in the library.`)) return;
        await call(`/collections/${collection.id}/delete`, { method: "POST", body: {} }); await draw(); onChange();
      }))), btn("New collection", async () => {
        const name = prompt("Collection name"); if (!name) return;
        await call("/collections", { method: "POST", body: { name } }); await draw(); onChange();
      }), btn("Close", () => close()));
  }
  close = showOverlay(content, { className: "pl-narrow" });
  await draw();
}

function canOpenWorkflowTab() {
  return typeof app.extensionManager?.workflow?.createNewTemporary === "function" && typeof app.loadGraphData === "function";
}

async function openWorkflowTab(id) {
  if (!canOpenWorkflowTab()) throw new Error("This frontend cannot open a separate workflow tab. Download the workflow JSON instead.");
  const data = await call(`/workflow/${id}/editor`);
  const clone = JSON.parse(JSON.stringify(data));
  clone.id = globalThis.crypto?.randomUUID?.() || "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (letter) => {
    const value = Math.floor(Math.random() * 16);
    return (letter === "x" ? value : (value & 3) | 8).toString(16);
  });
  const name = `Library-${id.slice(0, 8)}-${Date.now()}.json`;
  const workflow = app.extensionManager.workflow.createNewTemporary(name, clone);
  const result = await app.loadGraphData(clone, true, true, workflow);
  if (result === false) throw new Error("The workflow could not be opened. Its JSON is still available to download.");
}

function workflowActions(workflow) {
  return h("div", { class: "pl-row" },
    workflow.has_editor ? downloadLink(`/workflow/${workflow.id}/editor?download=1`, "Download workflow") : null,
    workflow.has_editor && canOpenWorkflowTab() ? btn("Open workflow in new tab", () => openWorkflowTab(workflow.id)) : null,
    workflow.has_api ? downloadLink(`/workflow/${workflow.id}/api?download=1`, "Download API graph") : null);
}

async function workflowList(pid, container, signal) {
  const { items } = await call(`/workflows/${pid}`, { signal });
  if (signal?.aborted) return;
  container.replaceChildren(...items.map((workflow, index) => h("div", {},
    h("span", { class: "pl-dim" }, `Workflow ${index + 1}${workflow.has_editor ? "" : " (API only)"}`), workflowActions(workflow))));
}

function generationGallery(pid) {
  const controller = new AbortController();
  const container = h("div", { class: "pl-gallery" });
  container.dispose = () => controller.abort();
  let offset = 0;
  let busy = false;
  const more = btn("Load more generations", load);
  const cards = h("div", { class: "pl-gallery-grid" });
  const previous = btn('Previous generations', () => {
    if (busy) return;
    offset = Math.max(0, offset - cards.children.length - 12);
    cards.replaceChildren();
    return load();
  });
  previous.hidden = true;
  container.append(cards, previous, more);
  async function load() {
    if (busy || controller.signal.aborted) return;
    busy = true; more.disabled = true;
    try {
      const { items, total } = await call(`/gallery/${pid}?offset=${offset}&limit=12`, { signal: controller.signal });
      if (controller.signal.aborted) return;
      for (const generation of items) {
        const mediaBox = h("div", { class: "pl-generation-preview" });
        if (generation.has_preview) mediaBox.append(h("img", { loading: "lazy", alt: "Generation preview", src: api.apiURL(`${API}/preview/${generation.id}?v=${generation.preview_version}`) }));
        else mediaBox.append(h("span", { class: "pl-dim" }, generation.media_type === "audio" ? "Audio" : "Preview unavailable"));
        const open = generation.available ? btn(generation.media_type === "image" ? "View image" : "Play media", () => {
          const tag = generation.media_type === "image" ? "img" : generation.media_type === "audio" ? "audio" : "video";
          let close;
          const media = h(tag, { class: "pl-player", src: api.apiURL(`${API}/media/${generation.id}`), controls: tag !== "img", preload: "metadata",
            onError: () => notify("This original is no longer available or its format cannot be played by this browser.", "warn") });
          close = showOverlay(h("div", { class: "pl-editor" }, media, btn("Close", () => close())),
            { className: "pl-library", onClose: () => { releaseMedia(media); } });
        }) : h("span", { class: "pl-dim" }, "Original missing, changed, or not linked locally");
        const snapshot = generation.snapshot || {};
        cards.append(h("div", { class: "pl-generation" }, mediaBox,
          h("div", { class: "pl-file" }, generation.path), h("div", { class: "pl-dim" }, new Date(generation.mtime * 1000).toLocaleString()), open,
          h("details", {}, h("summary", {}, "Prompts and settings"),
            h("div", { class: "pl-pre" }, bothText(snapshot)),
            ...(snapshot.extra || []).map((extra) => h("div", { class: "pl-pre" }, `${extra.label || extra.role}: ${extra.text}`)),
            h("div", { class: "pl-pre" }, JSON.stringify(snapshot.stages?.length ? snapshot.stages : snapshot.meta || {}, null, 2))),
          ...(generation.workflows || []).map(workflowActions)));
      }
      while (cards.children.length > 48) cards.children[0].remove();
      offset += items.length;
      more.hidden = offset >= total;
      previous.hidden = offset <= cards.children.length;
      if (!total) cards.append(h("div", { class: "pl-dim" }, "No source generations are linked to this entry."));
    } finally { busy = false; more.disabled = false; }
  }
  load().catch((error) => { if (error.name !== "AbortError") cards.append(h("div", {}, error.message)); });
  return container;
}

async function showCompare(leftId, rightId) {
  let data;
  try {
    data = await call(`/compare?left=${encodeURIComponent(leftId)}&right=${encodeURIComponent(rightId)}`);
  } catch (error) {
    return notify(error.message || "Could not compare prompts.", "error");
  }
  let close;
  const diffBlock = (title, lines) => h("div", { class: "pl-block" },
    h("strong", {}, title),
    h("div", { class: "pl-pre" }, lines.length ? lines.join("\n") : "No differences."));
  const metaRows = (data.meta_diff || []).map((row) => h("div", { class: "pl-row" },
    h("strong", {}, row.key),
    h("span", { class: row.changed ? "" : "pl-dim" }, `${JSON.stringify(row.left ?? "—")} -> ${JSON.stringify(row.right ?? "—")}`)));
  close = showOverlay(h("div", { class: "pl-editor" },
    h("strong", {}, `Compare #${data.left.id} vs #${data.right.id}`),
    h("div", { class: "pl-dim" }, `Positive similarity: ${Math.round(data.similarity.positive * 100)}% · Negative similarity: ${Math.round(data.similarity.negative * 100)}%${data.diff_truncated ? " · diff truncated" : ""}`),
    diffBlock("Positive diff", data.positive_diff || []),
    diffBlock("Negative diff", data.negative_diff || []),
    h("strong", {}, "Settings"),
    ...(metaRows.length ? metaRows : [h("div", { class: "pl-dim" }, "No metadata recorded.")]),
    btn("Close", () => close())), { className: "pl-library" });
}

async function showDuplicates(threshold = 0.75) {
  let data;
  try {
    data = await call(`/duplicates?threshold=${encodeURIComponent(threshold)}`);
  } catch (error) {
    return notify(error.message || "Could not check for duplicates.", "error");
  }
  let close;
  const thresholdSelect = h("select", { class: "pl-input pl-sort", "aria-label": "Similarity threshold" },
    ...[["0.6", "60% similar"], ["0.75", "75% similar"], ["0.9", "90% similar"], ["1", "Exact (100%)"]].map(([value, label]) =>
      h("option", { value, selected: Number(value) === Number(threshold) }, label)));
  thresholdSelect.addEventListener("change", () => {
    close();
    showDuplicates(Number(thresholdSelect.value));
  });
  const mergeAction = async (keepId, removeId, label) => {
    try {
      await call("/duplicates/merge", { method: "POST", body: { keep_id: keepId, remove_id: removeId, relink: true } });
      notify(label); reloadAll(); close(); await showDuplicates(threshold);
    } catch (error) { notify(error.message || "Merge failed.", "error"); }
  };
  const pairs = (data.pairs || []).map((pair) => h("div", { class: "pl-row" },
    h("span", {}, `${pair.left_title} ↔ ${pair.right_title} (${Math.round(pair.similarity * 100)}%${pair.exact ? " exact" : ""})`),
    btn("Compare", () => showCompare(pair.left_id, pair.right_id), { small: true }),
    btn("Merge → left", () => mergeAction(pair.left_id, pair.right_id, "Merged duplicate into left entry"), { small: true }),
    btn("Merge → right", () => mergeAction(pair.right_id, pair.left_id, "Merged duplicate into right entry"), { small: true }),
    btn("Hide right", async () => {
      try {
        await call(`/delete/${pair.right_id}`, { method: "POST" });
        notify("Duplicate hidden"); reloadAll(); close(); await showDuplicates(threshold);
      } catch (error) { notify(error.message || "Could not hide duplicate.", "error"); }
    }, { small: true, danger: true })));
  const seeds = (data.shared_seeds || []).map((group) => h("div", { class: "pl-dim" },
    `Seed ${group.seed}: ${group.prompts.map((p) => p.title).join(", ")}`));
  close = showOverlay(h("div", { class: "pl-editor" },
    h("div", { class: "pl-row" },
      h("strong", {}, `Duplicate check (scanned ${data.scanned} recent prompts${data.truncated ? ", truncated" : ""})`),
      thresholdSelect),
    h("strong", {}, "Similar prompts"),
    ...(pairs.length ? pairs : [h("div", { class: "pl-dim" }, "No near-duplicate prompts found.")]),
    h("strong", {}, "Shared seeds"),
    ...(seeds.length ? seeds : [h("div", { class: "pl-dim" }, "No shared seeds found.")]),
    btn("Close", () => close())), { className: "pl-narrow" });
}

async function showVersionHistory(pid, onRestored) {
  let data;
  try {
    data = await call(`/prompts/${encodeURIComponent(pid)}/versions`);
  } catch (error) {
    return notify(error.message || "Could not load version history.", "error");
  }
  let close;
  const rows = (data.items || []).map((item) => h("div", { class: "pl-block" },
    h("div", { class: "pl-dim" }, new Date(item.created_at * 1000).toLocaleString()),
    item.title ? h("strong", {}, item.title) : null,
    h("div", { class: "pl-pre" }, bothText(item)),
    btn("Restore this version", async () => {
      try {
        await call(`/prompts/${encodeURIComponent(pid)}/versions/${encodeURIComponent(item.id)}/restore`, { method: "POST" });
        notify("Prompt version restored"); close(); onRestored?.();
      } catch (error) {
        notify(error.message || "Could not restore version.", "error");
      }
    }, { small: true })));
  close = showOverlay(h("div", { class: "pl-editor" },
    h("strong", {}, `Version history for prompt #${pid}`),
    ...(rows.length ? rows : [h("div", { class: "pl-dim" }, "No previous versions saved yet.")]),
    btn("Close", () => close())), { className: "pl-narrow" });
}

function fmtBytes(n) {
  const value = Number(n || 0);
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(2)} MB`;
}

async function showLibrarySettings() {
  let settings, service, health;
  try {
    [settings, service, health] = await Promise.all([call("/settings"), call("/service"), call("/health")]);
  } catch (error) {
    return notify(error.message || "Could not load library settings.", "error");
  }
  const fields = {};
  const labels = { capture_enabled: "Capture outputs while ComfyUI runs", scan_interval: "Scan interval (seconds)",
    include_hidden: "Include hidden output folders", follow_symlinks: "Follow linked files and folders", allowed_external_roots: "Allowed external folders (one absolute path per line)", backup_enabled: "Automatic backups",
    backup_interval_hours: "Backup interval (hours)", backup_keep: "Scheduled backups to keep", archive_max_mb: "Maximum archive upload (MB)",
    archive_expanded_max_mb: "Maximum expanded archive (MB)" };
  const form = Object.entries(labels).map(([key, label]) => {
    const boolean = typeof settings[key] === "boolean";
    const input = h(key === "allowed_external_roots" ? "textarea" : "input", { class: boolean ? "" : "pl-input", type: boolean ? "checkbox" : "number" });
    if (boolean) input.checked = settings[key]; else input.value = key === "allowed_external_roots" ? (settings[key] || []).join("\n") : settings[key];
    fields[key] = input;
    return h("label", { class: "pl-row" }, input, h("span", {}, label));
  });
  const date = (value) => value ? new Date(value * 1000).toLocaleString() : "Not scheduled";
  const healthBox = h("div", { class: "pl-dim" },
    `DB: ${fmtBytes(health.database_bytes)} · WAL: ${fmtBytes(health.wal_bytes)} · Previews: ${fmtBytes((health.thumbs_bytes || 0) + (health.previews_bytes || 0))} · ` +
    `Prompts: ${health.counts?.prompts || 0} · Generations: ${health.counts?.generations || 0} · Missing files: ${health.counts?.missing_files || 0} · ` +
    `Lock wait max: ${(health.lock?.max_wait_ms || 0).toFixed(1)} ms · Hold max: ${(health.lock?.max_hold_ms || 0).toFixed(1)} ms`);
  let close;
  const content = h("div", { class: "pl-editor" }, h("strong", {}, "Library settings and backups"), ...form,
    h("div", { class: "pl-dim" }, `Capture service: ${service.running ? "running" : "stopped"} · Next scan: ${date(service.next_scan)} · Next backup: ${date(service.next_backup)}`),
    h("strong", {}, "Library health"),
    healthBox,
    h("div", { class: "pl-row" },
      btn("Check integrity", async () => {
        try {
          const result = await call("/health?integrity=1");
          notify(`Integrity: ${result.integrity_check} · FK issues: ${result.foreign_key_issues}`);
        } catch (error) {
          notify(error.message || "Integrity check failed.", "error");
        }
      }, { small: true }),
      btn("Checkpoint WAL", async () => {
        try {
          const result = await call("/health/checkpoint", { method: "POST" });
          notify(`WAL checkpoint: busy=${result.busy}, log=${result.log}, checkpointed=${result.checkpointed}`);
        } catch (error) {
          notify(error.message || "WAL checkpoint failed.", "error");
        }
      }, { small: true }),
      btn("Reclaim space", async () => {
        try {
          const result = await call("/health/reclaim", { method: "POST" });
          notify(`Reclaimed ${fmtBytes(result.reclaimed_bytes)} (DB now ${fmtBytes(result.after_bytes)})`);
        } catch (error) {
          notify(error.message || "Space reclaim failed.", "error");
        }
      }, { small: true })),
    service.last_error ? h("div", { class: "pl-notes" }, service.last_error) : null,
    btn("Save settings", async () => {
      const body = Object.fromEntries(Object.keys(labels).map((key) => [key, key === "allowed_external_roots" ? fields[key].value.split("\n").map((v) => v.trim()).filter(Boolean) : typeof settings[key] === "boolean" ? fields[key].checked : Number(fields[key].value)]));
      await call("/settings", { method: "POST", body }); notify("Library settings saved"); close();
    }, { primary: true }),
    btn("Back up now", async () => { const { job } = await call("/backups", { method: "POST", body: {} }); if (!await awaitJob(job, "Create backup")) return; close(); await showLibrarySettings(); }),
    h("strong", {}, "Backups"),
    ...service.backups.map((backup) => h("div", { class: "pl-row" }, h("span", {}, `${date(backup.created_at)} (${backup.scheduled ? "scheduled" : "manual / safety"})`),
      downloadLink(`/backups/${backup.id}/download`, "Download"), btn("Restore", async () => {
        if (!confirm("Replace the library with this backup? A safety backup of the current library will be created first. Output files are not changed.")) return;
        const { job } = await call(`/backups/${backup.id}/restore`, { method: "POST", body: { confirm: true } });
        if (!await awaitJob(job, "Restore library")) return;
        reloadAll(); close(); notify("Library restored; safety backup retained");
      }))),
    h("strong", {}, "Recent jobs"),
    ...(service.jobs || []).map((job) => h("div", { class: "pl-dim" }, `${job.kind}: ${job.state}${job.error ? " — " + job.error : ""}`,
      ['queued', 'running', 'uploading'].includes(job.state) ? btn('View progress', async () => { await awaitJob(job.id, job.kind); close(); await showLibrarySettings(); }) : null,
      job.state === 'complete' && ['export', 'import', 'import_preview'].includes(job.kind) ? downloadLink(`/jobs/${job.id}/download`, job.kind === 'export' ? 'Download archive' : 'Download report') : null,
      job.state === 'complete' && job.kind === 'import_preview' ? btn('Review import', () => showImportPreview(job.id, job.result)) : null)),
    btn("Close", () => close()));
  close = showOverlay(content, { className: "pl-narrow" });
}

/* ------------------------------------------------------------------ */
/* Styles                                                              */
/* ------------------------------------------------------------------ */

document.head.append(h("style", {}, CSS));

/* ------------------------------------------------------------------ */
/* Extension registration                                              */
/* ------------------------------------------------------------------ */

let setupComplete = false;
app.registerExtension({
  name: "PromptLibrary",

  commands: [
    {
      id: "PromptLibrary.Open",
      label: "Open Prompt Library",
      icon: "pi pi-book",
      function: () => openLibrary(),
    },
    {
      id: "PromptLibrary.SaveWorkflow",
      label: "Save current workflow's prompt to Prompt Library",
      icon: "pi pi-bookmark",
      function: () => saveCurrentWorkflow().catch((e) => notify(e.message, "error")),
    },
  ],

  setup() {
    if (setupComplete) return;
    setupComplete = true;
    if (app.extensionManager?.registerSidebarTab) {
      app.extensionManager.registerSidebarTab({
        id: "prompt-library",
        icon: "pi pi-book",
        title: "Prompts",
        tooltip: "Prompt Library",
        type: "custom",
        render: (container) => {
          container.style.height = "100%";
          return mountSidebar(container);
        },
      });
    } else {
      // Older frontends without sidebar tabs: a small floating button instead.
      document.body.append(h("div", { class: "pl-fab" }, btn("Prompt library", () => openLibrary())));
    }


  },

  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name !== "PromptLibrary" || nodeType.prototype._promptLibraryWidgets) return;
    nodeType.prototype._promptLibraryWidgets = true;
    const onNodeCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const result = onNodeCreated?.apply(this, arguments);
      const open = this.addWidget("button", "Open library", null, () => openLibrary({ targetNode: this }));
      const save = this.addWidget("button", "Save to library", null, async () => {
        const value = (name) => this.widgets.find((w) => w.name === name)?.value ?? "";
        const positive = value("positive");
        const negative = value("negative");
        if (!positive.trim() && !negative.trim()) return notify("Write a prompt in the node first.", "warn");
        try {
          const res = await call("/save", { method: "POST", body: { positive, negative } });
          notify(res.created ? "Saved to the library" : "Updated the existing library entry");
          reloadAll();
        } catch (e) {
          notify(e.message, "error");
        }
      });
      open.serialize = false;
      save.serialize = false;
      const size = this.computeSize();
      this.setSize([Math.max(size[0], 360), size[1]]);
      return result;
    };
  },
});
