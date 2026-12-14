const BASE = import.meta.env.VITE_API_URL || "";

async function req(path, options = {}) {
  const resp = await fetch(`${BASE}/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.detail || `${resp.status} ${resp.statusText}`);
  }
  return resp.json();
}

export const api = {
  runIngest: () => req("/ingest/run", { method: "POST" }),
  runAnalyze: () => req("/analyze/run", { method: "POST" }),
  clusters: (status = "") => req(`/clusters${status ? `?status=${status}` : ""}`),
  cluster: (id) => req(`/clusters/${id}`),
  generateBrief: (id) => req(`/clusters/${id}/brief`, { method: "POST" }),
  feedback: (id, body) => req(`/clusters/${id}/feedback`, { method: "POST", body: JSON.stringify(body) }),
  setStatus: (id, status) => req(`/clusters/${id}/status`, { method: "POST", body: JSON.stringify({ status }) }),
  submitTip: (body) => req("/tips", { method: "POST", body: JSON.stringify(body) }),
  signals: () => req("/signals"),
  watchlist: () => req("/watchlist"),
  createWatchlist: (body) => req("/watchlist", { method: "POST", body: JSON.stringify(body) }),
  deleteWatchlist: (id) => req(`/watchlist/${id}`, { method: "DELETE" }),
  clusterToWatchlist: (id) => req(`/clusters/${id}/watchlist`, { method: "POST" }),
  actors: () => req("/actors"),
  events: () => req("/events"),
  confirmEvent: (id) => req(`/events/${id}/confirm`, { method: "POST" }),
  dismissEvent: (id) => req(`/events/${id}/dismiss`, { method: "POST" }),
  metrics: () => req("/metrics"),
  timeseries: (id) => req(`/clusters/${id}/timeseries`),
  actorNetwork: () => req("/actors/network"),
  propagation: (id) => req(`/clusters/${id}/propagation`),
  discoveryTerms: () => req("/discovery/terms"),
  monitorTerm: (id) => req(`/discovery/terms/${id}/monitor`, { method: "POST" }),
  dismissTerm: (id) => req(`/discovery/terms/${id}/dismiss`, { method: "POST" }),
  log: (message) => req("/log", { method: "POST", body: JSON.stringify({ message }) }).catch(() => {}),
};
