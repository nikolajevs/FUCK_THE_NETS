// Scraper run journal: data/scraper-log.json (full output per run) merged with
// the per-store run history in data/health.json (older runs without logs).
const state = {
  stores: [],
  runs: [],
  search: "",
  store: "all",
  status: "all",
  expanded: new Set(),
  openLogs: new Set(),
};

const HEALTH_LABELS = {
  ok: "В норме",
  degraded: "Есть отклонения",
  failed: "Ошибка скрапера",
  restored: "Возвращён прошлый фид",
};

const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[character]));

const formatCount = value => Number(value || 0).toLocaleString("ru-RU");

function formatRunTime(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value || "—");
  return new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

function formatSeconds(value) {
  if (!Number.isFinite(Number(value))) return "";
  const seconds = Math.round(Number(value));
  return seconds >= 60 ? `${Math.floor(seconds / 60)} мин ${seconds % 60} с` : `${seconds} с`;
}

async function fetchJson(path) {
  const response = await fetch(path, { cache: "no-store" });
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

function buildRuns(log, health) {
  const byAt = new Map();
  for (const run of log?.runs || []) {
    if (!run?.at || !Array.isArray(run.stores)) continue;
    byAt.set(run.at, {
      at: run.at,
      seconds: Number.isFinite(Number(run.seconds)) ? Number(run.seconds) : null,
      scope: Array.isArray(run.scope) ? run.scope : null,
      hasLog: true,
      stores: run.stores.map(store => ({
        id: String(store.id || ""),
        label: String(store.label || store.id || ""),
        ok: store.ok !== false,
        seconds: Number.isFinite(Number(store.seconds)) ? Number(store.seconds) : null,
        status: String(store.status || "ok"),
        notes: Array.isArray(store.notes) ? store.notes.map(String) : [],
        metrics: store.metrics && typeof store.metrics === "object" ? store.metrics : {},
        lines: Array.isArray(store.lines) ? store.lines.map(String) : [],
        dropped: Number(store.dropped) || 0,
      })),
    });
  }
  // Older runs: group every store's health history entry by its run timestamp.
  const historyByAt = new Map();
  for (const [id, entry] of Object.entries(health?.stores || {})) {
    for (const item of entry?.history || []) {
      if (!item?.at) continue;
      if (!historyByAt.has(item.at)) historyByAt.set(item.at, []);
      historyByAt.get(item.at).push({
        id,
        label: String(entry.label || id),
        ok: item.status === "ok" || item.status === "degraded",
        seconds: null,
        status: String(item.status || "ok"),
        notes: [],
        metrics: item,
        lines: [],
        dropped: 0,
      });
    }
  }
  for (const [at, stores] of historyByAt) {
    if (byAt.has(at)) continue;
    byAt.set(at, { at, seconds: null, scope: null, hasLog: false, stores });
  }
  const order = new Map(state.stores.map((store, index) => [store.id, index]));
  const runs = [...byAt.values()].sort((a, b) => String(b.at).localeCompare(String(a.at)));
  for (const run of runs) {
    run.stores.sort((a, b) => (order.get(a.id) ?? 99) - (order.get(b.id) ?? 99));
  }
  return runs;
}

function storeMatches(store) {
  if (state.store !== "all" && store.id !== state.store) return false;
  if (state.status === "problem" && store.status === "ok") return false;
  if (state.status !== "all" && state.status !== "problem" && store.status !== state.status) return false;
  const query = state.search.trim().toLowerCase();
  if (!query) return true;
  if (store.label.toLowerCase().includes(query) || store.id.includes(query)) return true;
  if (store.notes.some(note => note.toLowerCase().includes(query))) return true;
  return store.lines.some(line => line.toLowerCase().includes(query));
}

function lineMatches(line) {
  const query = state.search.trim().toLowerCase();
  return Boolean(query) && line.toLowerCase().includes(query);
}

function renderStore(run, store) {
  const key = `${run.at}|${store.id}`;
  const metrics = store.metrics || {};
  const facts = [];
  if (Number.isFinite(Number(metrics.offers))) facts.push(`${formatCount(metrics.offers)} предл.`);
  if (Number.isFinite(Number(metrics.review))) facts.push(`${formatCount(metrics.review)} на проверке`);
  if (store.seconds !== null) facts.push(formatSeconds(store.seconds));
  const notes = store.notes.length ? `<div class="log-notes">${store.notes.map(escapeHtml).join("; ")}</div>` : "";
  const open = state.openLogs.has(key);
  const logButton = store.lines.length
    ? `<button class="log-toggle" type="button" data-log="${escapeHtml(key)}" aria-expanded="${open}">${open ? "Скрыть лог" : `Лог · ${store.lines.length} строк`}</button>`
    : '<span class="log-nolog">без лога</span>';
  const query = state.search.trim().toLowerCase();
  const hits = query ? store.lines.filter(lineMatches).length : 0;
  const logBody = open ? `<pre class="log-pre">${store.lines.map(line => {
    const text = escapeHtml(line);
    return lineMatches(line) ? `<mark>${text}</mark>` : text;
  }).join("\n")}</pre>` : "";
  return `<div class="log-store${store.status !== "ok" ? " is-problem" : ""}">
    <div class="log-store-row">
      <span class="table-status health-${escapeHtml(store.status)}">${escapeHtml(HEALTH_LABELS[store.status] || store.status)}</span>
      <strong class="log-store-name">${escapeHtml(store.label)}</strong>
      <span class="log-store-facts">${escapeHtml(facts.join(" · "))}${hits ? ` · совпадений в логе: ${hits}` : ""}</span>
      ${logButton}
    </div>
    ${notes}
    ${logBody}
  </div>`;
}

function render() {
  const container = document.querySelector("#logRuns");
  const query = state.search.trim().toLowerCase();
  const visible = [];
  for (const run of state.runs) {
    const stores = run.stores.filter(storeMatches);
    if (stores.length) visible.push({ run, stores });
  }
  document.querySelector("#logCount").textContent = `${formatCount(visible.length)} запуск(ов)`;
  if (!visible.length) {
    container.innerHTML = '<div class="queue-empty">Нет запусков по выбранным условиям.</div>';
    return;
  }
  container.innerHTML = visible.map(({ run, stores }) => {
    const problems = stores.filter(store => store.status !== "ok").length;
    const expanded = state.expanded.has(run.at) || Boolean(query);
    const chips = [
      `${stores.length} магазин(ов)`,
      problems ? `<span class="log-chip-problem">${problems} с проблемой</span>` : '<span class="log-chip-ok">все в норме</span>',
      run.seconds !== null ? formatSeconds(run.seconds) : "",
      run.hasLog ? "" : '<span class="log-chip-muted">без логов</span>',
      run.scope ? "частичный запуск" : "",
    ].filter(Boolean).join('<span class="log-chip-sep">·</span>');
    return `<article class="log-run${expanded ? " is-open" : ""}">
      <button class="log-run-head" type="button" data-run="${escapeHtml(run.at)}" aria-expanded="${expanded}">
        <span class="log-run-caret" aria-hidden="true">▸</span>
        <strong class="log-run-time">${escapeHtml(formatRunTime(run.at))}</strong>
        <span class="log-run-chips">${chips}</span>
      </button>
      <div class="log-run-body"${expanded ? "" : " hidden"}>${stores.map(store => renderStore(run, store)).join("")}</div>
    </article>`;
  }).join("");
}

function bindEvents() {
  document.querySelector("#logRuns").addEventListener("click", event => {
    const logButton = event.target.closest("[data-log]");
    if (logButton) {
      const key = logButton.dataset.log;
      if (state.openLogs.has(key)) state.openLogs.delete(key);
      else state.openLogs.add(key);
      render();
      return;
    }
    const head = event.target.closest("[data-run]");
    if (head) {
      const at = head.dataset.run;
      if (state.expanded.has(at)) state.expanded.delete(at);
      else state.expanded.add(at);
      render();
    }
  });
  document.querySelector("#logSearch").addEventListener("input", event => {
    state.search = event.target.value;
    state.openLogs.clear();
    if (state.search.trim()) {
      // Open the logs where the query matched, so hits are visible at once.
      const query = state.search.trim().toLowerCase();
      for (const run of state.runs) {
        for (const store of run.stores) {
          if (store.lines.some(line => line.toLowerCase().includes(query))) {
            state.openLogs.add(`${run.at}|${store.id}`);
          }
        }
      }
    }
    render();
  });
  document.querySelector("#logStore").addEventListener("change", event => {
    state.store = event.target.value;
    render();
  });
  document.querySelector("#logStatus").addEventListener("change", event => {
    state.status = event.target.value;
    render();
  });
}

async function init() {
  const [stores, health, log] = await Promise.all([
    fetchJson("data/stores.json").catch(() => null),
    fetchJson("data/health.json").catch(() => null),
    fetchJson("data/scraper-log.json").catch(() => null),
  ]);
  state.stores = (stores?.stores || []).filter(store => store?.id && store?.label);
  document.querySelector("#logStore").innerHTML = '<option value="all">Все магазины</option>'
    + state.stores.map(store => `<option value="${escapeHtml(store.id)}">${escapeHtml(store.label)}</option>`).join("");
  state.runs = buildRuns(log, health);
  if (state.runs.length) state.expanded.add(state.runs[0].at);
  const updated = log?.updatedAt || health?.updatedAt;
  document.querySelector("#logUpdated").textContent = updated ? `Обновлено ${formatRunTime(updated)}` : "Данные недоступны";
  bindEvents();
  render();
}

init().catch(error => {
  console.error(error);
  document.querySelector("#logRuns").innerHTML = '<div class="queue-empty">Не удалось загрузить журнал. Откройте страницу через локальный сервер или сайт.</div>';
});