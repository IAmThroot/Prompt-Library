import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import test from 'node:test';

const lifecycleSource = await readFile(new URL('../web/lifecycle.js', import.meta.url), 'utf8');
const lifecycle = await import('data:text/javascript;base64,' + Buffer.from(lifecycleSource).toString('base64'));

test('retained resources preserve loaded pages and dispose once', () => {
  const resources = lifecycle.retainedResources();
  let disposed = 0;
  const gallery = resources.get(1, () => ({ pages: [1, 2], dispose() { disposed++; } }));
  resources.prune([1]);
  assert.equal(resources.get(1, () => assert.fail()), gallery);
  assert.deepEqual(gallery.pages, [1, 2]);
  resources.dispose(); resources.dispose();
  assert.equal(disposed, 1);
});

test('new requests and panel disposal cancel obsolete work', () => {
  const parent = new AbortController();
  const requests = lifecycle.latestRequest(parent.signal);
  const old = requests.next();
  const current = requests.next();
  assert.equal(old.signal.aborted, true);
  assert.equal(old.current(), false);
  assert.equal(current.current(), true);
  parent.abort();
  assert.equal(current.signal.aborted, true);
  old.finish(); current.finish();
});

test('media disposal stops playback and releases source', () => {
  const operations = [];
  lifecycle.releaseMedia({ pause() { operations.push('pause'); }, removeAttribute(k) { operations.push(k); }, load() { operations.push('load'); } });
  assert.deepEqual(operations, ['pause', 'src', 'load']);
});

// Exercise the actual panel/gallery functions using a minimal DOM and mocked HTTP transport.
class Element {
  constructor(tag) { this.tag = tag; this.nodeType = 1; this.children = []; this.listeners = {}; this.style = {}; this.dataset = {}; this.classList = { add() {}, remove() {} }; this.isConnected = true; this.visible = true; }
  checkVisibility() { return this.visible; }
  append(...children) { for (let child of children) { if (!child || typeof child !== 'object') child = { nodeType: 3, textContent: String(child) }; child.parent?.removeChild(child); child.parent = this; this.children.push(child); } }
  removeChild(child) { this.children = this.children.filter((x) => x !== child); }
  replaceChildren(...children) { this.children = []; this.append(...children); }
  setAttribute(k, v) { this[k] = v; }
  removeAttribute(k) { delete this[k]; }
  addEventListener(k, fn) { (this.listeners[k] ||= []).push(fn); }
  remove() { this.parent?.removeChild(this); this.isConnected = false; }
  click() { for (const fn of this.listeners.click || []) fn({ target: this, stopPropagation() {} }); }
}
const text = (el) => el.textContent || el.children?.map(text).join('') || '';
const find = (el, predicate) => predicate(el) ? el : (el.children || []).map((x) => find(x, predicate)).find(Boolean);
const flush = () => new Promise((resolve) => setImmediate(resolve));
async function panelHarness(fetchApi) {
  const document = { createElement: (tag) => new Element(tag), createTextNode: (value) => ({ nodeType: 3, textContent: value }), addEventListener() {}, body: new Element('body'), head: new Element('head') };
  const context = vm.createContext({ document, AbortController, console, setTimeout, clearTimeout, setInterval, clearInterval, URLSearchParams, navigator: {}, confirm: () => true });
  const app = { registerExtension(extension) { this.extension = extension; } };
  const api = { fetchApi, apiURL: (path) => path };
  const source = await readFile(new URL('../web/prompt_library.js', import.meta.url), 'utf8');
  const module = new vm.SourceTextModule(source + '\nexport { createPanel, generationGallery, awaitJob, showImportPreview, mountSidebar, surfaces, scanObserver, openLibrary, fillLibraryNode, panels }; export const testApp = app; export const testDocument = document;', { context });
  await module.link(async (specifier) => {
    if (specifier === './lifecycle.js') return new vm.SourceTextModule(lifecycleSource, { context });
    if (specifier.startsWith('./')) return new vm.SourceTextModule(await readFile(new URL('../web/' + specifier.slice(2), import.meta.url), 'utf8'), { context });
    const key = specifier.includes('app.js') ? 'app' : 'api';
    return new vm.SyntheticModule([key], function () { this.setExport(key, key === 'app' ? app : api); }, { context });
  });
  await module.evaluate();
  return module.namespace;
}
const response = (data) => ({ ok: true, json: async () => data });

test('actual panel preserves gallery pages through selection rerenders', async () => {
  let galleryCalls = 0;
  const module = await panelHarness(async (path) => {
    if (path.endsWith('/collections')) return response({ items: [] });
    if (path.includes('/list?')) return response({ total: 1, items: [{ id: 1, positive: 'test', negative: '', media: [], meta: {}, kind: 'prompt' }] });
    if (path.includes('/gallery/')) { galleryCalls++; return response({ total: 2, items: [{ id: String(galleryCalls), path: 'image.png', mtime: 1, media_type: 'image', snapshot: {}, workflows: [] }] }); }
    if (path.includes('/files/')) return response({ files: [] });
    if (path.includes('/workflows/')) return response({ items: [] });
    throw Error(path);
  });
  const panel = module.createPanel();
  await panel.reload();
  find(panel.el, (x) => x.className === 'pl-head').click();
  await flush();
  find(panel.el, (x) => x.tag === 'button' && text(x) === 'Load more generations').click();
  await flush();
  const gallery = find(panel.el, (x) => x.className === 'pl-gallery');
  assert.equal(galleryCalls, 2);
  assert.equal(text(find(panel.el, (x) => x.className === 'pl-foot')).includes('null'), false);
  find(panel.el, (x) => x.tag === 'button' && text(x) === 'Select page').click();
  await flush();
  assert.equal(find(panel.el, (x) => x.className === 'pl-gallery'), gallery);
  assert.equal(galleryCalls, 2);
  await panel.reload();
  await flush();
  assert.notEqual(find(panel.el, (x) => x.className === 'pl-gallery'), gallery);
  assert.equal(galleryCalls, 3);
  panel.dispose();
});

test('closing job progress aborts observation and returns no completion result', async () => {
  let signal;
  let calls = 0;
  const module = await panelHarness((path, options) => {
    calls++;
    signal = options.signal;
    return new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(Object.assign(Error('aborted'), { name: 'AbortError' }))));
  });
  const pending = module.awaitJob('example', 'Export library');
  find(module.testDocument.body, (x) => x.tag === 'button' && text(x) === 'Close').click();
  assert.equal(await pending, null);
  assert.equal(signal.aborted, true);
  assert.equal(calls, 1);
});

test('actual gallery disposal aborts pending fetch', async () => {
  let signal;
  const module = await panelHarness((path, options) => {
    signal = options.signal;
    return new Promise((resolve, reject) => signal.addEventListener('abort', () => reject(Object.assign(Error('aborted'), { name: 'AbortError' }))));
  });
  const gallery = module.generationGallery(1);
  gallery.dispose();
  assert.equal(signal.aborted, true);
  await flush();
});

test('actual panel ignores stale responses and aborts on disposal', async () => {
  const pending = [];
  const module = await panelHarness((path, options) => {
    if (path.endsWith('/collections')) return Promise.resolve(response({ items: [] }));
    if (path.includes('/list?')) return new Promise((resolve) => pending.push({ resolve, signal: options.signal }));
    throw Error(path);
  });
  const panel = module.createPanel();
  const first = panel.reload(); await flush();
  const second = panel.reload(); await flush();
  assert.equal(pending[0].signal.aborted, true);
  const item = (positive) => ({ total: 1, items: [{ id: 1, positive, negative: '', media: [], meta: {}, kind: 'prompt' }] });
  pending[1].resolve(response(item('newer'))); await second;
  pending[0].resolve(response(item('stale'))); await first;
  assert.ok(find(panel.el, (x) => x.textContent === 'newer'));
  assert.equal(find(panel.el, (x) => x.textContent === 'stale'), undefined);
  const third = panel.reload(); await flush();
  panel.dispose();
  assert.equal(pending[2].signal.aborted, true);
  pending[2].resolve(response(item('disposed'))); await third;
  assert.equal(find(panel.el, (x) => x.textContent === 'disposed'), undefined);
});

test('shared status polling has one request and aborts when its last owner closes', async () => {
  const pending = [];
  const poll = lifecycle.sharedPoll((signal) => new Promise((resolve, reject) => {
    pending.push({ signal, resolve });
    signal.addEventListener('abort', () => reject(Object.assign(Error('abort'), { name: 'AbortError' })));
  }), { idleMs: 10000 });
  const received = [];
  const one = poll.subscribe((value) => received.push(value));
  const two = poll.subscribe((value) => received.push(value));
  try {
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(pending.length, 1);
    pending[0].resolve({ running: false }); await flush();
    assert.equal(received.length, 2);
    one(); poll.refresh();
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(pending.length, 2);
    two();
    assert.equal(pending[1].signal.aborted, true);
  } finally { poll.dispose(); }
});

test('surface registry releases invalid and replaced owners exactly once', () => {
  const registry = lifecycle.surfaceRegistry();
  let alive = true, disposed = 0, updates = 0;
  const entry = () => ({ valid: () => alive, update: () => updates++, dispose: () => disposed++ });
  registry.add('panel', entry()); registry.sync();
  registry.add('panel', entry());
  assert.equal(disposed, 1);
  alive = false; registry.sync(); registry.sync(); registry.dispose();
  assert.equal(disposed, 2);
  assert.equal(updates, 1);
});

test('hidden sidebars release panels, resume, and do not retain detached mounts', async () => {
  let listCalls = 0;
  const module = await panelHarness(async (path) => {
    if (path.endsWith('/collections')) return response({ items: [] });
    if (path.endsWith('/status')) return response({ running: false, finished: null });
    if (path.includes('/list?')) { listCalls++; return response({ total: 1, items: [{ id: 1, positive: 'large prompt', negative: '', media: [], meta: {} }] }); }
    throw Error(path);
  });
  const container = new Element('div');
  try {
    for (let i = 0; i < 20; i++) {
      module.mountSidebar(container); await flush();
      assert.equal(module.panels.size, 1);
      container.visible = false; module.surfaces.sync();
      assert.equal(module.panels.size, 0);
      assert.equal(container.children.length, 0);
      container.visible = true; module.surfaces.sync(); await flush();
      assert.equal(module.panels.size, 1);
    }
    container.isConnected = false; module.surfaces.sync();
    assert.equal(module.panels.size, 0);
    assert.equal(container.children.length, 0);
    assert.ok(listCalls >= 20);
  } finally { module.surfaces.dispose(); module.scanObserver.dispose(); }
});

test('node removal and graph switches close targeted libraries', async () => {
  const module = await panelHarness(async (path) => {
    if (path.endsWith('/collections')) return response({ items: [] });
    if (path.endsWith('/status')) return response({ running: false, finished: null });
    return response({ items: [], total: 0 });
  });
  const node = { id: 1 };
  const graph = { getNodeById: () => node };
  node.graph = graph; module.testApp.graph = graph;
  try {
    module.openLibrary({ targetNode: node }); await flush();
    assert.equal(module.panels.size, 1);
    module.testApp.graph = {};
    module.surfaces.sync(); assert.equal(module.panels.size, 0);
    module.testApp.graph = graph;
    module.openLibrary({ targetNode: node }); await flush();
    node.graph = null;
    module.surfaces.sync(); assert.equal(module.panels.size, 0);
  } finally { module.surfaces.dispose(); module.scanObserver.dispose(); }
});

test('pair insertion has one change boundary and rejects missing fields', async () => {
  const module = await panelHarness(async () => response({}));
  const changes = [];
  const node = { id: 1, widgets: [{ name: 'positive', value: '' }, { name: 'negative', value: '' }] };
  node.graph = { getNodeById: () => node, beforeChange: () => changes.push('before'), afterChange: () => changes.push('after') };
  module.fillLibraryNode(node, { positive: 'yes', negative: 'no' });
  assert.deepEqual(changes, ['before', 'after']);
  assert.deepEqual(node.widgets.map((w) => w.value), ['yes', 'no']);
  node.widgets.pop();
  assert.throws(() => module.fillLibraryNode(node, {}), /Both prompt fields/);
  assert.equal(changes.length, 2);
});

test('extension setup and node registration are idempotent', async () => {
  const module = await panelHarness(async () => response({}));
  let registrations = 0;
  module.testApp.extensionManager = { registerSidebarTab() { registrations++; } };
  module.testApp.extension.setup(); module.testApp.extension.setup();
  assert.equal(registrations, 1);
  function Node() {}
  module.testApp.extension.beforeRegisterNodeDef(Node, { name: 'PromptLibrary' });
  const original = Node.prototype.onNodeCreated;
  module.testApp.extension.beforeRegisterNodeDef(Node, { name: 'PromptLibrary' });
  assert.equal(Node.prototype.onNodeCreated, original);
  const legacy = await panelHarness(async () => response({}));
  legacy.testApp.extension.setup(); legacy.testApp.extension.setup();
  assert.equal(legacy.testDocument.body.children.filter((x) => x.className === 'pl-fab').length, 1);
});


test('reopened import preview displays conflict totals and commits its original job', async () => {
  let committed;
  const module = await panelHarness(async (path, options) => {
    if (path.endsWith('/import/commit')) { committed = JSON.parse(options.body); return response({ job: 'commit-job' }); }
    if (path.endsWith('/jobs/commit-job')) return response({ state: 'complete', result: {} });
    throw Error(path);
  });
  module.showImportPreview('preview-job', { new: 2, duplicates: 1, conflict_count: 200, conflicts_truncated: true,
    conflicts: [{ field: 'title', local: 'Keep me', imported: 'Other title' }] });
  assert.ok(text(module.testDocument.body).includes('200 annotation conflicts'));
  assert.ok(text(module.testDocument.body).includes('Keep me'));
  find(module.testDocument.body, (x) => x.tag === 'button' && text(x) === 'Import archive').click();
  await flush(); await flush();
  assert.deepEqual(committed, { preview_job: 'preview-job' });
  assert.ok(text(module.testDocument.body).includes('Download import report'));
});
