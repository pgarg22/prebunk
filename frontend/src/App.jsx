import React, { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";

const threatLevel = (score) => (score >= 7 ? "high" : score >= 4 ? "medium" : "low");

const VIEWS = [
  ["board", "Board"],
  ["discovery", "Discovery"],
  ["events", "Events"],
  ["watchlist", "Watchlist"],
  ["actors", "Actors"],
  ["metrics", "Metrics"],
];

/* ---------- shared bits ---------- */

function Modal({ title, onClose, children }) {
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>{title}</h3>
          <button className="btn quiet" onClick={onClose}>Close</button>
        </div>
        {children}
      </div>
    </div>
  );
}

function ScoreChip({ label, value }) {
  return (
    <span className="score-chip">
      <span className="score-chip-label">{label}</span>
      <span className="score-chip-value">{Number(value).toFixed(1)}</span>
    </span>
  );
}

/* ---------- board: list + detail ---------- */

function ClusterCard({ cluster, selected, onSelect }) {
  const level = threatLevel(cluster.threat_score);
  return (
    <button
      className={`cluster-card ${selected ? "selected" : ""}`}
      onClick={() => {
        api.log(`button: selected cluster ${cluster.id}: ${cluster.title.slice(0, 60)}`);
        onSelect(cluster.id);
      }}
    >
      <span className={`risk-spine ${level}`} style={{ "--fill": `${cluster.threat_score * 10}%` }} />
      <span className="cluster-card-body">
        <span className="cluster-card-top">
          <span className={`threat-score ${level}`}>{cluster.threat_score.toFixed(1)}</span>
          <span className={`status-tag ${cluster.status}`}>{cluster.status}</span>
        </span>
        <span className="cluster-title">{cluster.title}</span>
        <span className="cluster-meta">
          {cluster.signal_count} signal{cluster.signal_count === 1 ? "" : "s"}
          {cluster.coordination_score >= 5 && <span className="coord-badge">coordinated</span>}
          {cluster.watchlist_id && <span className="watch-badge">watchlist</span>}
          {cluster.novel && <span className="novel-badge">novel</span>}
        </span>
      </span>
    </button>
  );
}

function TimeSeriesChart({ clusterId }) {
  const [ts, setTs] = useState(null);
  const [prop, setProp] = useState([]);
  useEffect(() => {
    api.timeseries(clusterId).then(setTs).catch(() => setTs(null));
    api.propagation(clusterId).then(setProp).catch(() => setProp([]));
  }, [clusterId]);
  if (!ts || ts.series.every((d) => d.count === 0)) return null;
  const max = Math.max(...ts.series.map((d) => d.count), 1);
  const W = 560, H = 90, pad = 2;
  const bw = W / ts.series.length;
  const prebunkIdx = ts.prebunked_on ? ts.series.findIndex((d) => d.date === ts.prebunked_on) : -1;
  return (
    <section className="panel-section">
      <h3>Signal volume, last 14 days</h3>
      <svg viewBox={`0 0 ${W} ${H}`} className="ts-chart" role="img"
        aria-label="Daily signal counts for this narrative">
        {ts.series.map((d, i) => {
          const h = (d.count / max) * (H - 14);
          return (
            <rect key={d.date} x={i * bw + pad} y={H - h} width={bw - pad * 2} height={h}
              className={i === ts.series.length - 1 ? "ts-bar today" : "ts-bar"}>
              <title>{`${d.date}: ${d.count}`}</title>
            </rect>
          );
        })}
        {prebunkIdx >= 0 && (
          <line x1={prebunkIdx * bw + bw / 2} y1={0} x2={prebunkIdx * bw + bw / 2} y2={H}
            className="ts-prebunk-line" />
        )}
      </svg>
      <p className="cluster-meta">
        Velocity: {ts.velocity_per_day >= 0 ? "+" : ""}{ts.velocity_per_day} signals/day vs yesterday
        {ts.prebunked_on ? ` · line marks prebunk publication (${ts.prebunked_on})` : ""}
      </p>
      {ts.growth && ts.growth.phase !== "dormant" && (
        <p className="cluster-meta">
          Trajectory: <strong>{ts.growth.phase}</strong>
          {ts.growth.doubling_time_days && ` · doubling every ${ts.growth.doubling_time_days} days`}
          {ts.growth.predicted_peak_date && ` · estimated peak ${ts.growth.predicted_peak_date}`}
          {ts.growth.peak_date_range && ts.growth.peak_date_range[0] !== ts.growth.peak_date_range[1] &&
            ` (range ${ts.growth.peak_date_range[0]} to ${ts.growth.peak_date_range[1]}, rough estimate)`}
        </p>
      )}
      {prop.length > 0 && (
        <p className="cluster-meta">
          Propagation: {prop.map((p) => `${p.leader} leads ${p.follower} by ~${p.lag_hours}h (corr ${p.correlation})`).join(" · ")}
        </p>
      )}
      {ts.hawkes && ts.hawkes.branching_ratio !== null && (
        <p className="cluster-meta">
          Cascade dynamics: branching ratio <strong>{ts.hawkes.branching_ratio}</strong> ({ts.hawkes.regime}).
          {ts.hawkes.regime === "supercritical" && " Self-sustaining: each post triggers more than one follow-up on average."}
          {ts.hawkes.regime === "near-critical" && " Close to self-sustaining; small pushes could tip it."}
          {ts.hawkes.regime === "subcritical" && " Dying on its own without external amplification."}
        </p>
      )}
    </section>
  );
}

function FeedbackPanel({ clusterId, feedback, onSaved }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (stillSpreading) => {
    setBusy(true);
    try {
      await api.feedback(clusterId, { still_spreading: stillSpreading, note });
      setNote("");
      onSaved();
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel-section">
      <h3>Post-publication tracking</h3>
      <p className="hint">Tracked automatically: once a cluster is marked prebunked, each analysis run compares signal volume before vs after and records the result below. The buttons remain as a manual journalist override.</p>
      <textarea rows={2} placeholder="Observation note (optional)" value={note}
        onChange={(e) => setNote(e.target.value)} />
      <div className="btn-row">
        <button className="btn danger" disabled={busy} onClick={() => send(true)}>Still spreading</button>
        <button className="btn success" disabled={busy} onClick={() => send(false)}>Contained</button>
      </div>
      {feedback.length > 0 && (
        <ul className="feedback-list">
          {feedback.map((f) => (
            <li key={f.id}>
              <span className={`fb-dot ${f.still_spreading ? "bad" : "good"}`} />
              <span className="source-tag">{f.kind === "auto" ? "auto" : "manual"}</span>
              {f.still_spreading ? "Still spreading" : "Contained"}
              {f.note ? ` — ${f.note}` : ""}
              <span className="fb-date">{f.created_at?.slice(0, 10)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ClusterDetail({ clusterId, onChanged }) {
  const [data, setData] = useState(null);
  const [briefBusy, setBriefBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      setData(await api.cluster(clusterId));
    } catch (e) {
      setError(e.message);
    }
  }, [clusterId]);

  useEffect(() => { setData(null); load(); }, [load]);

  if (error) return <div className="detail-empty">Could not load cluster: {error}</div>;
  if (!data) return <div className="detail-empty">Loading narrative…</div>;

  const { cluster, signals, briefs, feedback } = data;
  const latestBrief = briefs[0];

  const makeBrief = async () => {
    setBriefBusy(true);
    setError("");
    try {
      await api.generateBrief(cluster.id);
      await load();
    } catch (e) {
      setError(e.message);
    } finally {
      setBriefBusy(false);
    }
  };

  const setStatus = async (status) => {
    await api.setStatus(cluster.id, status);
    await load();
    onChanged();
  };

  return (
    <div className="detail">
      <header className="detail-header">
        <div>
          <h2>{cluster.title}</h2>
          <p className="summary">{cluster.summary}</p>
        </div>
        <div className={`threat-badge ${threatLevel(cluster.threat_score)}`}>
          <span className="threat-badge-score">{cluster.threat_score.toFixed(1)}</span>
          <span className="threat-badge-label">threat</span>
        </div>
      </header>

      <div className="score-row">
        <ScoreChip label="virality" value={cluster.virality} />
        <ScoreChip label="harm" value={cluster.harm} />
        <ScoreChip label="technique" value={cluster.technique_alignment} />
        <ScoreChip label="coordination" value={cluster.coordination_score} />
        {data.bayes && <ScoreChip label="adjusted" value={data.bayes.adjusted_threat} />}
      </div>
      {(data.bayes || data.spread_probability !== null) && (
        <p className="cluster-meta">
          {data.bayes && `Evidence-adjusted threat ${data.bayes.adjusted_threat} (LLM prior ${data.bayes.prior_threat}, shrunk toward observed activity: ${data.bayes.evidence.platforms_7d} platforms in 7d).`}
          {data.spread_probability !== null && ` Historically, scores like this kept spreading ${Math.round(data.spread_probability * 100)}% of the time.`}
        </p>
      )}

      {cluster.coordination_evidence.length > 0 && (
        <div className="coord-evidence">
          <strong>Coordination evidence (statistical):</strong>
          <ul>{cluster.coordination_evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
        </div>
      )}

      {cluster.techniques.length > 0 && (
        <div className="technique-row">
          {cluster.techniques.map((t) => <span key={t} className="technique-tag">{t}</span>)}
        </div>
      )}
      {cluster.rationale && <p className="rationale">{cluster.rationale}</p>}

      <div className="btn-row">
        <button className="btn primary" disabled={briefBusy} onClick={makeBrief}>
          {briefBusy ? "Generating brief…" : latestBrief ? "Regenerate prebunk brief" : "Generate prebunk brief"}
        </button>
        {cluster.status !== "prebunked" && (
          <button className="btn" onClick={() => setStatus("prebunked")}>Mark prebunked</button>
        )}
        {cluster.status !== "dismissed" && (
          <button className="btn quiet" onClick={() => setStatus("dismissed")}>Dismiss</button>
        )}
        {cluster.status !== "open" && (
          <button className="btn quiet" onClick={() => setStatus("open")}>Reopen</button>
        )}
        {!cluster.watchlist_id && (
          <button className="btn quiet"
            onClick={async () => { await api.clusterToWatchlist(cluster.id); await load(); }}>
            Add playbook to watchlist
          </button>
        )}
      </div>
      {error && <p className="error-text">{error}</p>}

      {latestBrief && (
        <section className="panel-section brief">
          <h3>Prebunk brief</h3>
          <pre className="brief-md">{latestBrief.full_markdown}</pre>
          <button className="btn quiet"
            onClick={() => { api.log("button: copied brief markdown"); navigator.clipboard.writeText(latestBrief.full_markdown); }}>
            Copy markdown
          </button>
        </section>
      )}

      <TimeSeriesChart clusterId={cluster.id} />

      <FeedbackPanel clusterId={cluster.id} feedback={feedback} onSaved={load} />

      <section className="panel-section">
        <h3>Signals ({signals.length})</h3>
        <ul className="signal-list">
          {signals.map((s) => (
            <li key={s.id}>
              <span className={`source-tag ${s.source}`}>{s.source}</span>
              <span className="signal-text">
                {s.url
                  ? <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.text.slice(0, 120)}</a>
                  : (s.title || s.text.slice(0, 120))}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function Board({ clusters, selected, onSelect, statusFilter, setStatusFilter, onChanged }) {
  return (
    <div className="board">
      <aside className="sidebar">
        <div className="filter-row">
          {["", "forecast", "open", "prebunked", "dismissed"].map((s) => (
            <button key={s || "all"} className={`filter ${statusFilter === s ? "active" : ""}`}
              onClick={() => setStatusFilter(s)}>
              {s || "all"}
            </button>
          ))}
        </div>
        {clusters.length === 0 ? (
          <div className="empty-state">
            <p>No narratives yet.</p>
            <p className="hint">Collect signals, then run analysis to build the triage board.</p>
          </div>
        ) : (
          clusters.map((c) => (
            <ClusterCard key={c.id} cluster={c} selected={selected === c.id} onSelect={onSelect} />
          ))
        )}
      </aside>
      <main className="main-panel">
        {selected ? (
          <ClusterDetail clusterId={selected} onChanged={onChanged} />
        ) : (
          <div className="detail-empty">
            <p>Select a narrative from the list.</p>
            <p className="hint">Signals, scores, charts, and the prebunk brief appear here.</p>
          </div>
        )}
      </main>
    </div>
  );
}

/* ---------- full-page views ---------- */

function TipForm({ onSubmitted }) {
  const [form, setForm] = useState({ title: "", text: "", url: "", author: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async () => {
    if (!form.title.trim()) return setError("A short headline for the tip is required.");
    setBusy(true);
    setError("");
    try {
      await api.submitTip(form);
      setForm({ title: "", text: "", url: "", author: "" });
      onSubmitted();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack">
      <input placeholder="Short headline of the claim you are seeing" value={form.title}
        onChange={(e) => setForm({ ...form, title: e.target.value })} />
      <textarea placeholder="What is being claimed, where, and by whom?" rows={3} value={form.text}
        onChange={(e) => setForm({ ...form, text: e.target.value })} />
      <div className="two-col">
        <input placeholder="Link (optional)" value={form.url}
          onChange={(e) => setForm({ ...form, url: e.target.value })} />
        <input placeholder="Your name (optional)" value={form.author}
          onChange={(e) => setForm({ ...form, author: e.target.value })} />
      </div>
      {error && <p className="error-text">{error}</p>}
      <button className="btn primary" disabled={busy} onClick={submit}>
        {busy ? "Saving tip" : "Save tip"}
      </button>
    </div>
  );
}

function DiscoveryView() {
  const [terms, setTerms] = useState([]);
  const load = useCallback(async () => setTerms(await api.discoveryTerms()), []);
  useEffect(() => { load(); }, [load]);
  const rising = terms.filter((t) => t.status === "new");
  const monitored = terms.filter((t) => t.status === "monitored");
  return (
    <div className="view">
      <h2>Discovery</h2>
      <p className="hint">Words and phrases spiking across ingested signals versus the past week. Monitor a term to feed it into all keyword-driven searches; dismiss noise.</p>
      {rising.length === 0 && <p className="empty-note">Nothing unusual rising right now. Terms appear after analysis runs on fresh signals.</p>}
      {rising.map((t) => (
        <div key={t.id} className="row-card">
          <div>
            <strong>{t.term}</strong>
            <span className="cluster-meta"> {t.today_count}x in 24h · {t.ratio}x above baseline</span>
          </div>
          <div className="btn-row tight">
            <button className="btn success" onClick={async () => { await api.monitorTerm(t.id); await load(); }}>Monitor</button>
            <button className="btn quiet" onClick={async () => { await api.dismissTerm(t.id); await load(); }}>Dismiss</button>
          </div>
        </div>
      ))}
      {monitored.length > 0 && (
        <>
          <h3>Monitored terms</h3>
          {monitored.map((t) => (
            <div key={t.id} className="row-card">
              <div>
                <strong>{t.term}</strong>
                {t.auto_adopted && <span className="watch-badge">auto</span>}
                <span className="cluster-meta"> feeding all keyword searches</span>
              </div>
              <button className="btn quiet" onClick={async () => { await api.dismissTerm(t.id); await load(); }}>Remove</button>
            </div>
          ))}
        </>
      )}
    </div>
  );
}

function EventsView() {
  const [events, setEvents] = useState([]);
  const load = useCallback(async () => setEvents(await api.events()), []);
  useEffect(() => { load(); }, [load]);
  return (
    <div className="view">
      <h2>Upcoming events</h2>
      <p className="hint">Events extracted from your news signals. Confirmed events get forecast narratives on the next analysis run; dismiss anything wrong or irrelevant.</p>
      {events.length === 0 && <p className="empty-note">No upcoming events tracked. They appear after analysis runs on news signals.</p>}
      {events.map((e) => (
        <div key={e.id} className="row-card">
          <div>
            <strong>{e.title}</strong>
            <span className="cluster-meta"> {e.date}{e.event_type ? ` · ${e.event_type}` : ""}</span>
            {e.confirmed
              ? <span className="watch-badge">confirmed</span>
              : <span className="coord-badge">awaiting confirmation</span>}
            <div className="cluster-meta">{e.why_risky}</div>
          </div>
          <div className="btn-row tight">
            {!e.confirmed && (
              <button className="btn success" onClick={async () => { await api.confirmEvent(e.id); await load(); }}>Confirm</button>
            )}
            <button className="btn quiet" onClick={async () => { await api.dismissEvent(e.id); await load(); }}>Dismiss</button>
          </div>
        </div>
      ))}
    </div>
  );
}

function WatchlistView() {
  const [entries, setEntries] = useState([]);
  const [form, setForm] = useState({ title: "", keywords: "", notes: "" });
  const [error, setError] = useState("");
  const load = useCallback(async () => setEntries(await api.watchlist()), []);
  useEffect(() => { load(); }, [load]);
  const add = async () => {
    const keywords = form.keywords.split(",").map((k) => k.trim()).filter(Boolean);
    if (!form.title.trim() || keywords.length === 0) {
      return setError("Title and at least one keyword are required.");
    }
    setError("");
    try {
      await api.createWatchlist({ title: form.title, keywords, notes: form.notes });
      setForm({ title: "", keywords: "", notes: "" });
      await load();
    } catch (e) {
      setError(e.message);
    }
  };
  return (
    <div className="view">
      <h2>Playbook watchlist</h2>
      <p className="hint">Recurring narratives to anticipate. New signals matching these keywords are clustered and alerted automatically, before LLM analysis.</p>
      {entries.map((w) => (
        <div key={w.id} className="row-card">
          <div>
            <strong>{w.title}</strong>
            <span className="cluster-meta"> {w.keywords.join(", ")}</span>
          </div>
          <button className="btn quiet" onClick={async () => { await api.deleteWatchlist(w.id); await load(); }}>Remove</button>
        </div>
      ))}
      <div className="stack add-form">
        <h3>Add a playbook</h3>
        <input placeholder="Playbook name, e.g. Diaspora vote fraud" value={form.title}
          onChange={(e) => setForm({ ...form, title: e.target.value })} />
        <input placeholder="Trigger keywords, comma separated" value={form.keywords}
          onChange={(e) => setForm({ ...form, keywords: e.target.value })} />
        <input placeholder="Notes (optional)" value={form.notes}
          onChange={(e) => setForm({ ...form, notes: e.target.value })} />
        {error && <p className="error-text">{error}</p>}
        <button className="btn primary" onClick={add}>Add to watchlist</button>
      </div>
    </div>
  );
}

function ActorsView() {
  const [actors, setActors] = useState([]);
  const [network, setNetwork] = useState([]);
  useEffect(() => { api.actors().then(setActors); api.actorNetwork().then(setNetwork); }, []);
  return (
    <div className="view">
      <h2>Recurring actors</h2>
      <p className="hint">Accounts and channels appearing across multiple narratives. Statistical leads for amplification, not proof of coordination.</p>
      {actors.length === 0 && <p className="empty-note">No clustered signals with authors yet.</p>}
      {actors.map((a) => (
        <div key={`${a.source}-${a.author}`} className="row-card">
          <div>
            <span className={`source-tag ${a.source}`}>{a.source}</span>{" "}
            <strong>{a.author}</strong>
            <span className="cluster-meta"> {a.signals} signals across {a.narratives} narrative{a.narratives === 1 ? "" : "s"}</span>
            <div className="cluster-meta">{a.sample_narratives.join(" · ")}</div>
            {a.indicators && a.indicators.posts_per_day !== null && (
              <div className="cluster-meta">
                {a.indicators.posts_per_day}/day
                {a.indicators.interval_cv !== null && ` · interval regularity ${a.indicators.interval_cv}`}
                {a.indicators.odd_hours_share > 0 && ` · ${Math.round(a.indicators.odd_hours_share * 100)}% posted 00:00-05:00 UTC`}
                {a.indicators.bot_like && <span className="coord-badge">bot-like timing</span>}
              </div>
            )}
          </div>
        </div>
      ))}
      {network.length > 0 && (
        <>
          <h3>Co-occurring actors</h3>
          <p className="hint">Pairs repeatedly active in the same narratives. A statistical lead, not proof of coordination.</p>
          {network.map((p, i) => (
            <div key={i} className="row-card">
              <div>{p.actors.join("  +  ")}
                <span className="cluster-meta"> together in {p.shared_narratives} narratives</span>
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}

function MetricsView() {
  const [m, setM] = useState(null);
  useEffect(() => { api.metrics().then(setM); }, []);
  if (!m) return <div className="view"><p className="hint">Loading metrics…</p></div>;
  const stat = (label, value) => (
    <div className="metric">
      <div className="metric-value">{value ?? "n/a"}</div>
      <div className="metric-label">{label}</div>
    </div>
  );
  return (
    <div className="view">
      <h2>Pilot metrics</h2>
      <p className="hint">Computed live from the database, matching the concept note's success metrics.</p>
      <div className="metric-grid">
        {stat("Narratives detected", m.narratives_total)}
        {stat("Signals collected", m.signals_total)}
        {stat("Avg hours: detection to brief", m.avg_hours_detection_to_brief)}
        {stat("Avg hours: detection to prebunk", m.avg_hours_detection_to_prebunk)}
        {stat("Prebunks contained", m.prebunk_outcomes.contained)}
        {stat("Prebunks still spreading", m.prebunk_outcomes.still_spreading)}
        {stat("Forecasts made", m.forecasts.created)}
        {stat("Forecasts materialized", m.forecasts.materialized)}
        {stat("Avg score of contained", m.calibration.avg_score_contained)}
        {stat("Avg score of still-spreading", m.calibration.avg_score_still_spreading)}
        {stat("Half-life, prebunked (days)", m.decay.avg_half_life_days_prebunked)}
        {stat("Half-life, not prebunked (days)", m.decay.avg_half_life_days_not_prebunked)}
      </div>
      {m.calibration.well_calibrated !== null && (
        <p className="cluster-meta">
          {m.calibration.well_calibrated
            ? "Scoring is directionally calibrated: narratives that kept spreading had scored higher."
            : "Scoring is currently miscalibrated: contained narratives scored higher than spreading ones. The learning loop feeds this back automatically."}
        </p>
      )}
      {m.decay.avg_half_life_days_prebunked !== null && m.decay.avg_half_life_days_not_prebunked !== null && (
        <p className="cluster-meta">
          Prebunked narratives decayed {m.decay.avg_half_life_days_prebunked < m.decay.avg_half_life_days_not_prebunked ? "faster" : "slower"} than
          others (n={m.decay.n_prebunked} vs {m.decay.n_not_prebunked}). Descriptive comparison only; pilot samples are too small for significance claims.
        </p>
      )}
      {m.survival && m.survival.active && (
        <p className="cluster-meta">
          Survival analysis: median narrative lifetime {m.survival.median_lifetime_days_prebunked}d prebunked vs {m.survival.median_lifetime_days_other}d not
          (log-rank p={m.survival.logrank_p}, n={m.survival.n_prebunked}+{m.survival.n_other}).
        </p>
      )}
      {m.survival && !m.survival.active && (
        <p className="cluster-meta">Survival analysis arms once {5}+ narratives per group have ended ({m.survival.ended_prebunked} prebunked, {m.survival.ended_other} other so far).</p>
      )}
      {m.score_calibration && (
        <p className="cluster-meta">
          {m.score_calibration.active
            ? `Statistical score calibration active on ${m.score_calibration.n_outcomes} outcomes.`
            : `Statistical score calibration collecting data: ${m.score_calibration.n_outcomes} outcomes so far (${m.score_calibration.note}).`}
        </p>
      )}
      <p className="cluster-meta">
        Signals by source: {Object.entries(m.signals_by_source).map(([k, v]) => `${k} ${v}`).join(" · ") || "none yet"}
      </p>
    </div>
  );
}

/* ---------- app shell ---------- */

export default function App() {
  const [view, setViewState] = useState("board");
  const [clusters, setClusters] = useState([]);
  const [selected, setSelected] = useState(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [showTip, setShowTip] = useState(false);
  const [activity, setActivity] = useState("");
  const [busy, setBusy] = useState(false);

  const announce = useCallback((msg) => { setActivity(msg); api.log(`displayed: ${msg}`); }, []);
  const setView = (v) => { api.log(`button: opened ${v} view`); setViewState(v); };

  const loadClusters = useCallback(async () => {
    try {
      setClusters(await api.clusters(statusFilter));
    } catch (e) {
      announce(`Could not reach the API: ${e.message}`);
    }
  }, [statusFilter, announce]);

  useEffect(() => { loadClusters(); }, [loadClusters]);

  const runIngest = async () => {
    setBusy(true);
    announce("Collecting signals from configured sources…");
    try {
      const res = await api.runIngest();
      announce("Ingestion: " + Object.entries(res).map(([k, v]) => `${k} ${v}`).join(" · "));
    } catch (e) {
      announce(`Ingestion failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  const runAnalyze = async () => {
    setBusy(true);
    announce("Clustering signals and scoring narratives…");
    try {
      const res = await api.runAnalyze();
      announce(`Analysis: ${res.processed} signals processed, ${res.new_clusters} new narratives, ${res.noise} marked noise.`);
      await loadClusters();
    } catch (e) {
      announce(`Analysis failed: ${e.message}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="wordmark">
          <span className="wordmark-main">Prebunk Desk</span>
          <span className="wordmark-sub">early-warning workflow for disinformation</span>
        </div>
        <div className="topbar-actions">
          <button className="btn" disabled={busy} onClick={runIngest}>Collect signals</button>
          <button className="btn" disabled={busy} onClick={runAnalyze}>Analyze narratives</button>
          <button className="btn primary"
            onClick={() => { api.log("button: opened tip form"); setShowTip(true); }}>
            New tip
          </button>
        </div>
      </header>

      <nav className="tabs">
        {VIEWS.map(([id, label]) => (
          <button key={id} className={`tab ${view === id ? "active" : ""}`} onClick={() => setView(id)}>
            {label}
          </button>
        ))}
      </nav>

      {activity && <div className="activity-bar">{activity}</div>}

      <div className="content">
        {view === "board" && (
          <Board clusters={clusters} selected={selected} onSelect={setSelected}
            statusFilter={statusFilter} setStatusFilter={setStatusFilter} onChanged={loadClusters} />
        )}
        {view === "discovery" && <div className="view-scroll"><DiscoveryView /></div>}
        {view === "events" && <div className="view-scroll"><EventsView /></div>}
        {view === "watchlist" && <div className="view-scroll"><WatchlistView /></div>}
        {view === "actors" && <div className="view-scroll"><ActorsView /></div>}
        {view === "metrics" && <div className="view-scroll"><MetricsView /></div>}
      </div>

      {showTip && (
        <Modal title="Submit a journalist tip" onClose={() => setShowTip(false)}>
          <TipForm onSubmitted={() => { setShowTip(false); announce("Tip saved. Run analysis to triage it."); }} />
        </Modal>
      )}
    </div>
  );
}
