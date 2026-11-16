// Small lifecycle primitives kept independent of ComfyUI and the DOM for testing.
export function latestRequest(parentSignal) {
  let current;
  return {
    next() {
      current?.abort();
      const controller = new AbortController();
      current = controller;
      const abort = () => controller.abort();
      if (parentSignal?.aborted) abort();
      else parentSignal?.addEventListener('abort', abort, { once: true });
      const detach = () => parentSignal?.removeEventListener('abort', abort);
      controller.signal.addEventListener('abort', detach, { once: true });
      return {
        signal: controller.signal,
        current: () => current === controller && !controller.signal.aborted,
        finish: () => { detach(); controller.signal.removeEventListener('abort', detach); },
      };
    },
    dispose() { current?.abort(); },
  };
}

export function retainedResources() {
  const items = new Map();
  return {
    get(key, create) {
      if (!items.has(key)) items.set(key, create());
      return items.get(key);
    },
    prune(keys) {
      const keep = new Set(keys);
      for (const [key, item] of items) {
        if (!keep.has(key)) { item.dispose?.(); items.delete(key); }
      }
    },
    dispose() { this.prune([]); },
  };
}

export function releaseMedia(media) {
  media.pause?.();
  media.removeAttribute('src');
  media.load?.();
}

// One request stream shared by panels and manual scan observers.
export function sharedPoll(fetchStatus, { idleMs = 2000, busyMs = 500, timeoutMs = 10000 } = {}) {
  const subscribers = new Set();
  let timer, controller, generation = 0;
  const cancel = () => {
    generation++;
    clearTimeout(timer);
    controller?.abort();
    controller = undefined;
  };
  async function poll() {
    if (!subscribers.size) return;
    const mine = ++generation;
    const request = new AbortController();
    controller = request;
    const deadline = setTimeout(() => request.abort(), timeoutMs);
    let running = false;
    try {
      const value = await fetchStatus(request.signal);
      if (mine !== generation || request.signal.aborted) return;
      running = value.running;
      for (const listener of [...subscribers]) listener.next(value);
    } catch (error) {
      if (mine === generation) for (const listener of [...subscribers]) listener.error?.(error);
    } finally {
      clearTimeout(deadline);
      if (mine === generation) {
        controller = undefined;
        if (subscribers.size) timer = setTimeout(poll, running ? busyMs : idleMs);
      }
    }
  }
  return {
    subscribe(next, error) {
      const listener = { next, error };
      subscribers.add(listener);
      if (subscribers.size === 1) timer = setTimeout(poll, 0);
      return () => { subscribers.delete(listener); if (!subscribers.size) cancel(); };
    },
    refresh() { cancel(); if (subscribers.size) timer = setTimeout(poll, 0); },
    dispose() { subscribers.clear(); cancel(); },
  };
}

// Watches ownership even on older frontends without sidebar unmount callbacks.
// The timer exists only while there are registered surfaces.
export function surfaceRegistry({ intervalMs = 1000 } = {}) {
  const entries = new Map();
  let timer;
  function remove(key) {
    const entry = entries.get(key);
    if (!entry) return;
    entries.delete(key);
    entry.dispose();
    if (!entries.size) { clearInterval(timer); timer = undefined; }
  }
  function sync() {
    for (const [key, entry] of [...entries]) {
      if (!entry.valid()) remove(key);
      else entry.update();
    }
  }
  return {
    add(key, entry) {
      remove(key);
      entries.set(key, entry);
      if (!timer) timer = setInterval(sync, intervalMs);
      return () => remove(key);
    },
    sync,
    dispose() { for (const key of [...entries.keys()]) remove(key); },
  };
}
