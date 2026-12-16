// Shared by the website and the standalone WebView.
const SonicAPI = (() => {
  const vercel = 'https://anything-to-audio-am.vercel.app';
  const space = 'https://mohammed-ashraf-shaik-sonicam.hf.space';
  const primary = window.SONICAM_BACKEND_URL ||
    (/^https?:$/.test(location.protocol) ? location.origin : vercel);
  // Keep self-hosted uploads on their original server.
  const hosts = [vercel, space].includes(primary)
    ? [primary, primary === vercel ? space : vercel] : [primary];
  const health = new Map();
  let active = primary;
  let revision = 0;

  class RequestError extends Error {
    constructor(message, retry = false, status = 0) {
      super(message);
      this.retry = retry;
      this.status = status;
    }
  }

  function checkCancelled(signal) {
    if (signal && signal.aborted) throw new DOMException('Cancelled', 'AbortError');
  }

  // Keep the deadline and the cancel action live through the response body,
  // including slow or stalled JSON. Each attempt owns its own timeout.
  async function requestJSON(url, options, signal, timeout = 10000) {
    checkCancelled(signal);
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (signal) signal.addEventListener('abort', abort, { once: true });
    const timer = setTimeout(abort, timeout);
    try {
      const response = await fetch(url, { ...options, signal: controller.signal });
      const text = await response.text();
      checkCancelled(signal);
      let data;
      try { data = JSON.parse(text); } catch (_) { /* e.g. hosting error pages */ }
      const status = response.status;
      if (!response.ok) {
        const detail = data && (data.detail || data.message || data.error);
        const message = typeof detail === 'string' && detail.trim() ? detail :
          status === 413 ? 'This file is too large for the server. Try a shorter clip.' :
          'The service returned an error (' + status + '). Please try again.';
        throw new RequestError(message, status >= 500 || [404, 408, 429].includes(status), status);
      }
      if (!data || typeof data !== 'object') {
        throw new RequestError('Unexpected server response. Please try again.', true);
      }
      return data;
    } catch (error) {
      checkCancelled(signal);
      if (error instanceof RequestError) throw error;
      if (controller.signal.aborted) {
        throw new RequestError('The server took too long. Try a shorter clip or another link.', true);
      }
      throw new RequestError('Could not reach the service. Check your connection and try again.', true);
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', abort);
    }
  }

  function status(state) {
    const badge = document.getElementById('systemBadge');
    const labels = { checking: 'Checking', ready: 'Ready', offline: 'Offline', unavailable: 'Retry' };
    badge.classList.toggle('is-checking', state === 'checking');
    badge.classList.toggle('is-offline', state === 'offline' || state === 'unavailable');
    document.getElementById('statusText').textContent = labels[state];
    document.getElementById('pipelineEngineTag').textContent = hosts.length === 1
      ? 'Server' : active === space ? 'Cloud 2' : 'Cloud 1';
  }

  async function probe(host, signal) {
    try {
      const data = await requestJSON(host + '/api/health', { cache: 'no-store' }, signal, 12000);
      return data.status === 'healthy' && data.ffmpeg_configured !== false;
    } catch (_) {
      return false;
    }
  }

  async function refresh() {
    const current = ++revision;
    if (!navigator.onLine) {
      health.clear();
      status('offline');
      return;
    }
    status('checking');
    const results = new Map();
    await Promise.all(hosts.map(async host => {
      const ok = await probe(host);
      if (current !== revision) return;
      health.set(host, ok);
      results.set(host, ok);
      if (ok && (host === primary || !results.get(primary))) {
        active = host;
        status('ready');
      }
    }));
    if (current === revision && !hosts.some(host => results.get(host))) status('unavailable');
  }

  async function recognize(path, options, signal, size = 0) {
    checkCancelled(signal);
    if (!navigator.onLine) {
      status('offline');
      throw new RequestError('You’re offline. Reconnect to identify music.');
    }
    ++revision;
    const large = size > 4 * 1024 * 1024;
    const candidates = [active, ...hosts.filter(h => h !== active)].filter(h => !large || h !== vercel);
    let failure;
    for (const host of candidates) {
      checkCancelled(signal);
      // Don't send a large original file to a sleeping or paused server.
      if (large && host === space && !health.get(host)) {
        const available = await probe(host, signal);
        checkCancelled(signal);
        health.set(host, available);
        if (!available) {
          if (!health.get(primary)) refresh();
          throw new RequestError('Large uploads are unavailable. Try a shorter clip under 4 MB or use the mic.');
        }
      }
      try {
        const data = await requestJSON(host + path, options, signal, 55000);
        if (data.success === false) {
          throw new RequestError(data.message || data.error || 'Recognition is temporarily unavailable.', true);
        }
        if (typeof data.matched !== 'boolean' || (data.matched && !(data.song && data.song.title))) {
          throw new RequestError('Unexpected recognition response. Try again.', true);
        }
        active = host;
        health.set(host, true);
        status('ready');
        return data;
      } catch (error) {
        checkCancelled(signal);
        if (!error.retry && !(error.status === 413 && host === vercel)) {
          if (error.status) status('ready');
          throw error;
        }
        health.set(host, false);
        if (!failure) failure = error;
      }
    }
    status(navigator.onLine ? 'unavailable' : 'offline');
    throw failure || new RequestError('Please try a shorter clip.');
  }

  function parseInput(raw) {
    const text = raw.trim();
    const match = text.match(/https?:\/\/[^\s<>"'\]]+/i);
    let link = match ? match[0].replace(/[.,;:!?]+$/, '') : text;
    if (match && link.endsWith(')') && !link.includes('(')) link = link.slice(0, -1);
    if (!match) {
      if (!/^(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?$/i.test(link)) return { query: text };
      link = 'https://' + link;
    }
    try { return { url: new URL(link) }; } catch (_) { return { query: text }; }
  }

  return { refresh, recognize, requestJSON, checkCancelled, parseInput, cloud: hosts.length > 1 };
})();
