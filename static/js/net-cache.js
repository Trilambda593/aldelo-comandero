/**
 * Aldelo Comandero - Capa de Red Resiliente y Caché Local de Catálogo (Opción A)
 * - En APK Android: la UI (HTML/CSS/JS/imágenes) carga 100% local desde assets del APK.
 * - Todas las llamadas /api/... se redirigen al servidor/microservicio configurado (IP o host).
 * - El catálogo (menú, grupos, platos, modificadores, descuentos, zonas) se cachea localmente
 *   para responder en 0 ms incluso con señal Wi-Fi débil o microcortes.
 * - Las peticiones dinámicas usan timeout + reintentos automáticos sin sacar al mesero de pantalla.
 */
(function () {
  'use strict';

  const CACHE_PREFIX = 'aldelo_api_cache_v1:';
  const SYNC_TS_KEY = 'aldelo_catalog_last_sync_v1';
  const API_BASE_KEY = 'aldelo_api_base';
  const REVALIDATE_MS = 5 * 60 * 1000;      // 5 min: refresco silencioso en segundo plano
  const AUTO_SYNC_INTERVAL_MS = 30 * 60 * 1000; // 30 min: pre-sincronización completa
  const GET_TIMEOUT_MS = 6500;
  const MENU_GROUPS_NET_FIRST_MS = 2500;
  const WRITE_TIMEOUT_MS = 15000;

  function getLocalDateStamp() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  function getCacheKey(path) {
    if (path === '/api/menu/groups') {
      return `${path}?day=${getLocalDateStamp()}`;
    }
    return path;
  }

  const nativeFetch = window.fetch.bind(window);
  const memCache = new Map();
  const inflightRevalidate = new Set();

  function isLocalApkOrigin() {
    const h = (window.location && window.location.hostname) || '';
    const p = (window.location && window.location.protocol) || '';
    return h === 'appassets.androidplatform.net' || p === 'file:';
  }

  function normalizeBase(url) {
    if (!url) return '';
    let u = String(url).trim();
    if (!u) return '';
    if (!/^https?:\/\//i.test(u)) u = 'http://' + u;
    while (u.endsWith('/')) u = u.slice(0, -1);
    return u;
  }

  function resolveInitialApiBase() {
    try {
      if (window.AndroidBridge && typeof window.AndroidBridge.getServerUrl === 'function') {
        const fromAndroid = normalizeBase(window.AndroidBridge.getServerUrl());
        if (fromAndroid) {
          localStorage.setItem(API_BASE_KEY, fromAndroid);
          return fromAndroid;
        }
      }
    } catch (_) {}

    if (isLocalApkOrigin()) {
      const saved = normalizeBase(localStorage.getItem(API_BASE_KEY) || '');
      return saved || 'http://192.168.100.7:8000';
    }
    return ''; // Navegador normal apuntando al propio servidor FastAPI
  }

  let apiBase = resolveInitialApiBase();

  function isCacheableCatalogPath(path) {
    if (path === '/api/menu/groups') return true;
    if (path.startsWith('/api/menu/items')) return true; // items, choices, modifiers
    if (path === '/api/modifiers') return true;
    if (path === '/api/discounts') return true;
    if (path === '/api/table-groups') return true;
    if (path === '/api/backoffice/ui-buttons') return true;
    if (path === '/api/auth/employees-summary') return true;
    return false;
  }

  function readCache(path) {
    const key = getCacheKey(path);
    if (memCache.has(key)) {
      return memCache.get(key);
    }
    try {
      const raw = localStorage.getItem(CACHE_PREFIX + key);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed.body === 'string') {
        memCache.set(key, parsed);
        return parsed;
      }
    } catch (_) {}
    return null;
  }

  function writeCache(path, bodyText) {
    const key = getCacheKey(path);
    const entry = { ts: Date.now(), body: bodyText };
    memCache.set(key, entry);
    try {
      localStorage.setItem(CACHE_PREFIX + key, JSON.stringify(entry));
    } catch (e) {
      // Si localStorage está lleno, mantenemos al menos la caché en memoria
      try {
        evictOldestCacheEntries(5);
        localStorage.setItem(CACHE_PREFIX + key, JSON.stringify(entry));
      } catch (_) {}
    }
  }

  function evictOldestCacheEntries(count) {
    const items = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith(CACHE_PREFIX)) {
        try {
          const parsed = JSON.parse(localStorage.getItem(k) || '{}');
          items.push({ k, ts: parsed.ts || 0 });
        } catch (_) {
          items.push({ k, ts: 0 });
        }
      }
    }
    items.sort((a, b) => a.ts - b.ts);
    for (let i = 0; i < Math.min(count, items.length); i++) {
      localStorage.removeItem(items[i].k);
    }
  }

  function clearCatalogCache() {
    memCache.clear();
    try {
      const toDelete = [];
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k && k.startsWith(CACHE_PREFIX)) toDelete.push(k);
      }
      toDelete.forEach((k) => localStorage.removeItem(k));
      localStorage.removeItem(SYNC_TS_KEY);
    } catch (_) {}
  }

  function buildJsonResponse(bodyText, cacheStatus) {
    return new Response(bodyText, {
      status: 200,
      statusText: 'OK',
      headers: {
        'Content-Type': 'application/json; charset=utf-8',
        'X-Aldelo-Cache': cacheStatus || 'HIT'
      }
    });
  }

  function generateUuid() {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return window.crypto.randomUUID();
    }
    return 'req-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  }

  // --- Indicador visual discreto de señal / caché ---
  let statusPillEl = null;
  let lastNetState = 'idle';

  function ensureStatusPill() {
    if (statusPillEl || !document.body) return statusPillEl;
    const pill = document.createElement('div');
    pill.id = 'aldelo-net-pill';
    pill.style.cssText = [
      'position:fixed',
      'top:4px',
      'left:50%',
      'transform:translateX(-50%)',
      'z-index:99999',
      'display:flex',
      'align-items:center',
      'gap:5px',
      'padding:2px 9px',
      'border-radius:14px',
      'font-family:sans-serif',
      'font-size:11px',
      'font-weight:600',
      'color:#e2e8f0',
      'background:rgba(15,23,42,0.82)',
      'border:1px solid rgba(148,163,184,0.35)',
      'cursor:pointer',
      'user-select:none',
      'backdrop-filter:blur(4px)',
      'white-space:nowrap'
    ].join(';');
    pill.title = 'Toca para sincronizar el menú con el servidor';
    pill.innerHTML = '<span id="aldelo-net-dot" style="width:8px;height:8px;border-radius:50%;background:#22c55e;display:inline-block;"></span><span id="aldelo-net-text">Local OK</span>';
    pill.addEventListener('click', () => {
      window.aldeloSyncCatalog(true);
    });
    document.body.appendChild(pill);
    statusPillEl = pill;
    return pill;
  }

  function setNetStatus(state, customText) {
    lastNetState = state;
    const pill = ensureStatusPill();
    if (!pill) return;
    const dot = pill.querySelector('#aldelo-net-dot');
    const txt = pill.querySelector('#aldelo-net-text');
    if (!dot || !txt) return;

    if (state === 'online') {
      dot.style.background = '#22c55e';
      txt.textContent = customText || 'OK';
      // En estado online normal, mantenerlo compacto en la esquina superior derecha para no tapar títulos en celular
      pill.style.left = 'auto';
      pill.style.right = '6px';
      pill.style.transform = 'none';
      pill.style.top = '3px';
      pill.style.opacity = '0.78';
      txt.style.display = 'none';
    } else if (state === 'syncing') {
      dot.style.background = '#38bdf8';
      txt.textContent = customText || 'Sincronizando...';
      pill.style.left = '50%';
      pill.style.right = 'auto';
      pill.style.transform = 'translateX(-50%)';
      pill.style.opacity = '0.95';
      txt.style.display = 'inline';
    } else if (state === 'retrying') {
      dot.style.background = '#f59e0b';
      txt.textContent = customText || 'Señal débil...';
      pill.style.left = '50%';
      pill.style.right = 'auto';
      pill.style.transform = 'translateX(-50%)';
      pill.style.opacity = '0.98';
      txt.style.display = 'inline';
    } else if (state === 'offline') {
      dot.style.background = '#ef4444';
      txt.textContent = customText || 'Sin señal (caché)';
      pill.style.left = '50%';
      pill.style.right = 'auto';
      pill.style.transform = 'translateX(-50%)';
      pill.style.opacity = '0.98';
      txt.style.display = 'inline';
    }
  }

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  async function fetchWithTimeout(fullUrl, init, timeoutMs) {
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    let timer = null;
    const opts = Object.assign({}, init || {});
    if (controller && !opts.signal) {
      opts.signal = controller.signal;
      timer = setTimeout(() => controller.abort(), timeoutMs);
    }
    try {
      return await nativeFetch(fullUrl, opts);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function fetchWithRetry(fullUrl, init, isWrite) {
    const maxAttempts = isWrite ? 1 : 3;
    const timeoutMs = isWrite ? WRITE_TIMEOUT_MS : GET_TIMEOUT_MS;
    const delays = [350, 900];
    let lastErr = null;

    for (let attempt = 0; attempt < maxAttempts; attempt++) {
      try {
        if (attempt > 0) {
          setNetStatus('retrying', `Reintentando (${attempt}/${maxAttempts - 1})...`);
        }
        const res = await fetchWithTimeout(fullUrl, init, timeoutMs);
        setNetStatus('online');
        return res;
      } catch (err) {
        lastErr = err;
        if (attempt < maxAttempts - 1) {
          await sleep(delays[attempt] || 800);
        }
      }
    }
    setNetStatus('offline');
    throw lastErr;
  }

  function backgroundRevalidate(path, fullUrl) {
    if (inflightRevalidate.has(path)) return;
    inflightRevalidate.add(path);
    fetchWithTimeout(fullUrl, { method: 'GET' }, GET_TIMEOUT_MS)
      .then((res) => {
        if (!res.ok) return null;
        return res.text();
      })
      .then((text) => {
        if (text && text.length > 0) {
          writeCache(path, text);
          setNetStatus('online');
        }
      })
      .catch(() => {})
      .finally(() => {
        inflightRevalidate.delete(path);
      });
  }

  // --- Interceptor global de window.fetch ---
  window.fetch = async function (input, init) {
    const rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
    if (!rawUrl.startsWith('/api/')) {
      return nativeFetch(input, init);
    }

    const method = ((init && init.method) || (typeof input !== 'string' && input && input.method) || 'GET').toUpperCase();
    const isWrite = method !== 'GET' && method !== 'HEAD';
    const fullUrl = apiBase ? (apiBase + rawUrl) : rawUrl;

    // Adjuntar clave de idempotencia en envíos de pedidos para evitar duplicados en reintentos
    let finalInit = init;
    if (isWrite && rawUrl.startsWith('/api/orders')) {
      const headers = new Headers((init && init.headers) || {});
      if (!headers.has('X-Idempotency-Key')) {
        headers.set('X-Idempotency-Key', generateUuid());
      }
      finalInit = Object.assign({}, init || {}, { headers });
    }

    // /api/menu/groups depende del día de la semana y horario (MenuGroupSchedule / AvailStartTime):
    // usar Network-First con timeout corto + respaldo de caché del MISMO día (YYYY-MM-DD).
    if (!isWrite && rawUrl === '/api/menu/groups') {
      try {
        const res = await fetchWithTimeout(fullUrl, finalInit, MENU_GROUPS_NET_FIRST_MS);
        if (res.ok) {
          const text = await res.clone().text();
          if (text) writeCache(rawUrl, text);
          setNetStatus('online');
          return res;
        }
      } catch (_) {
        // Fallback a caché de HOY si la red está lenta o caída
      }
      const todayCached = readCache(rawUrl);
      if (todayCached) {
        return buildJsonResponse(todayCached.body, 'FALLBACK');
      }
      const res = await fetchWithRetry(fullUrl, finalInit, false);
      if (res.ok) {
        const text = await res.clone().text();
        if (text) writeCache(rawUrl, text);
      }
      return res;
    }

    // Estrategia Cache-First + Stale-While-Revalidate para catálogo estático
    if (!isWrite && isCacheableCatalogPath(rawUrl)) {
      const cached = readCache(rawUrl);
      if (cached) {
        if (Date.now() - cached.ts > REVALIDATE_MS) {
          backgroundRevalidate(rawUrl, fullUrl);
        }
        return buildJsonResponse(cached.body, 'HIT');
      }

      try {
        const res = await fetchWithRetry(fullUrl, finalInit, false);
        if (res.ok) {
          const text = await res.clone().text();
          if (text) writeCache(rawUrl, text);
        }
        return res;
      } catch (err) {
        throw err;
      }
    }

    // Peticiones dinámicas (mesas, cuentas abiertas, crear comanda, imprimir)
    return fetchWithRetry(fullUrl, finalInit, isWrite);
  };

  // --- Sincronización completa de catálogo para trabajar con Wi-Fi débil ---
  async function syncCatalog(showFeedback) {
    setNetStatus('syncing', 'Sincronizando menú...');
    let okCount = 0;
    try {
      const coreEndpoints = [
        '/api/info',
        '/api/backoffice/ui-buttons',
        '/api/auth/employees-summary',
        '/api/table-groups',
        '/api/discounts',
        '/api/modifiers',
        '/api/menu/groups'
      ];

      let groupsData = [];
      for (const ep of coreEndpoints) {
        try {
          const res = await fetchWithTimeout((apiBase || '') + ep, { method: 'GET' }, GET_TIMEOUT_MS);
          if (res.ok) {
            const text = await res.text();
            if (isCacheableCatalogPath(ep)) {
              writeCache(ep, text);
            }
            okCount++;
            if (ep === '/api/menu/groups') {
              const parsed = JSON.parse(text);
              groupsData = Array.isArray(parsed) ? parsed : (parsed.groups || []);
            }
          }
        } catch (_) {}
      }

      // Descargar los platos de cada grupo en lotes pequeños de 2 para no saturar Wi-Fi débil
      const groupIds = groupsData
        .map((g) => g.id || g.MenuGroupID || g.group_id)
        .filter((id) => id !== undefined && id !== null);

      for (let i = 0; i < groupIds.length; i += 2) {
        const batch = groupIds.slice(i, i + 2);
        await Promise.all(
          batch.map(async (gid) => {
            const ep = `/api/menu/items?group_id=${gid}`;
            try {
              const res = await fetchWithTimeout((apiBase || '') + ep, { method: 'GET' }, GET_TIMEOUT_MS);
              if (res.ok) {
                const text = await res.text();
                writeCache(ep, text);
                okCount++;
              }
            } catch (_) {}
          })
        );
      }

      if (okCount > 0) {
        localStorage.setItem(SYNC_TS_KEY, String(Date.now()));
        setNetStatus('online', `Menú listo (${okCount})`);
        if (window.app && typeof window.app.checkNetworkInfo === 'function') {
          window.app.checkNetworkInfo();
        }
        if (showFeedback && window.app && typeof window.app.showToast === 'function') {
          window.app.showToast(`Catálogo sincronizado (${okCount} módulos en caché local)`);
        }
      } else {
        setNetStatus('offline', 'Sin conexión al servidor');
        if (showFeedback && window.app && typeof window.app.showToast === 'function') {
          window.app.showToast('No se pudo conectar al servidor. Usando caché local.', '⚠️');
        }
      }
    } catch (_) {
      setNetStatus('offline');
    }
  }

  // API pública para MainActivity.java y depuración
  window.aldeloGetApiBase = function () {
    return apiBase;
  };

  window.aldeloSetApiBase = function (newUrl, shouldSync) {
    const normalized = normalizeBase(newUrl);
    if (normalized !== apiBase) {
      apiBase = normalized;
      try {
        localStorage.setItem(API_BASE_KEY, apiBase);
      } catch (_) {}
      clearCatalogCache();
    }
    if (shouldSync) {
      if (window.app && typeof window.app.checkNetworkInfo === 'function') {
        window.app.checkNetworkInfo();
      }
      syncCatalog(true);
    }
  };

  window.aldeloSyncCatalog = syncCatalog;
  window.aldeloClearCatalogCache = clearCatalogCache;

  // Inicializar indicador y sincronización automática en segundo plano
  window.addEventListener('DOMContentLoaded', () => {
    ensureStatusPill();
    setTimeout(() => {
      const lastSync = parseInt(localStorage.getItem(SYNC_TS_KEY) || '0', 10);
      if (!lastSync || Date.now() - lastSync > AUTO_SYNC_INTERVAL_MS) {
        syncCatalog(false);
      } else {
        setNetStatus('online', 'Menú en caché');
      }
    }, 1800);
  });
})();
