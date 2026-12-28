"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, CheckCircle2, CircleAlert, Clock3, Database, RefreshCw, Search, ShieldCheck, Users } from "lucide-react";
import { navigate } from "../libs/navigate";

type RecordValue = Record<string, unknown>;
type Tab = "overview" | "rounds" | "clients" | "updates" | "artifacts" | "blockchain";

const tabs: { id: Tab; label: string }[] = [
  { id: "overview", label: "Overview" },
  { id: "rounds", label: "Rounds" },
  { id: "clients", label: "Clients" },
  { id: "updates", label: "Updates" },
  { id: "artifacts", label: "Artifacts" },
  { id: "blockchain", label: "Blockchain" },
];
const refreshIntervalMs = Math.max(1, Number(process.env.NEXT_PUBLIC_REFRESH_INTERVAL_SECONDS || "15")) * 1000;

function text(value: unknown, fallback = "—") {
  return value === null || value === undefined || value === "" ? fallback : String(value);
}

function date(value: unknown) {
  if (!value) return "—";
  const parsed = new Date(String(value));
  return Number.isNaN(parsed.getTime()) ? text(value) : parsed.toLocaleString();
}

function statusClass(status: unknown) {
  const normalized = String(status || "").toUpperCase();
  if (["ACTIVE", "ONLINE", "VERIFIED", "AGGREGATED", "CONFIRMED"].includes(normalized)) return "status status-good";
  if (["FAILED", "REJECTED", "OFFLINE"].includes(normalized)) return "status status-bad";
  return "status status-warn";
}

function Table({ columns, rows, onSelect }: {
  columns: { key: string; label: string; mono?: boolean; isDate?: boolean }[];
  rows: RecordValue[];
  onSelect: (row: RecordValue) => void;
}) {
  if (!rows.length) {
    return (
      <div className="empty-state">
        <Database size={22} aria-hidden="true" />
        <strong>No records match this view</strong>
        <span>Try clearing the filter or refresh when the next event arrives.</span>
      </div>
    );
  }
  return (
    <div className="table-wrap">
      <table className="console-table clickable">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col">{column.label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => {
            const rowLabel = text(row.id || row.update_id || row.tx_hash || row.entity_id, `row ${index + 1}`);
            return (
              <tr
                key={String(row.id || row.update_id || row.entity_id || index)}
                tabIndex={0}
                aria-label={`View details for ${rowLabel}`}
                onClick={() => onSelect(row)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onSelect(row);
                  }
                }}
              >
                {columns.map((column) => {
                  const value = row[column.key];
                  const isStatus = column.key === "status" || column.key === "is_active";
                  const formatted = column.isDate ? date(value) : text(value);
                  return (
                    <td
                      key={column.key}
                      className={column.mono ? "mono cell-truncate" : undefined}
                      title={!isStatus && formatted !== "—" ? formatted : undefined}
                    >
                      {isStatus ? (
                        <span className={statusClass(column.key === "is_active" ? (value ? "ACTIVE" : "OFFLINE") : value)}>
                          {column.key === "is_active" ? (value ? "ONLINE" : "OFFLINE") : text(value)}
                        </span>
                      ) : (
                        formatted
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Metric({ label, value, detail, icon: Icon, tone }: { label: string; value: string | number; detail: string; icon: typeof Activity; tone: string }) {
  return (
    <div className={`metric-card ${tone}`}>
      <div className="metric-icon">
        <Icon size={18} aria-hidden="true" />
      </div>
      <div>
        <span>{label}</span>
        <strong>{value}</strong>
        <small>{detail}</small>
      </div>
    </div>
  );
}

export default function OperationsConsole() {
  const [tab, setTab] = useState<Tab>("overview");
  const [federations, setFederations] = useState<RecordValue[]>([]);
  const [selectedFederation, setSelectedFederation] = useState("");
  const [data, setData] = useState({ clients: [], rounds: [], updates: [], artifacts: [], transactions: [] } as Record<string, RecordValue[]>);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("ALL");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [authRequired, setAuthRequired] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [selected, setSelected] = useState<RecordValue | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);
  const lastFocusedRef = useRef<HTMLElement | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError("");
    try {
      const get = async (endpoint: string) => {
        const headers: HeadersInit = {
          Accept: "application/json",
        };
        const response = await fetch(`/api/dashboard${endpoint}`, { cache: "no-store", headers });
        if (response.status === 401) {
          setAuthRequired(true);
          navigate("/login?error=session_expired");
          throw new Error("Session expired. Redirecting to sign in…");
        }
        if (response.status === 429) {
          throw new Error("Too many requests. Please wait a moment and try again.");
        }
        if (!response.ok) throw new Error(`Dashboard API returned ${response.status}`);
        const payload = await response.json();
        return payload.data || [];
      };
      const nextFederations = await get("/federations?limit=100");
      setAuthRequired(false);
      const federationId = selectedFederation || String(nextFederations[0]?.id || "");
      const [clients, rounds, updates, artifacts, transactions] = federationId
        ? await Promise.all([
            get(`/clients/federation/${federationId}`),
            get(`/rounds/federation/${federationId}`),
            get(`/updates/federation/${federationId}`),
            get(`/artifacts/federation/${federationId}`),
            get("/blockchain/transactions/public?limit=100").catch(() => []),
          ])
        : [[], [], [], [], []];
      setFederations(nextFederations);
      if (!selectedFederation && federationId) setSelectedFederation(federationId);
      setData({ clients, rounds, updates, artifacts, transactions });
      setLastUpdated(new Date());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unable to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, [selectedFederation]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const interval = window.setInterval(() => void load(true), refreshIntervalMs);
    return () => window.clearInterval(interval);
  }, [load]);
  useEffect(() => { setPage(1); }, [query, status, tab, selectedFederation]);

  useEffect(() => {
    if (!selected) return;
    lastFocusedRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelected(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
      lastFocusedRef.current?.focus();
    };
  }, [selected]);

  const activeFederation = federations.find((item) => String(item.id) === selectedFederation);
  const allRecords = useMemo(
    () => data[tab === "overview" ? "updates" : tab === "blockchain" ? "transactions" : tab] || [],
    [data, tab],
  );
  const filtered = useMemo(() => allRecords.filter((row) => {
    const matchesQuery = !query || JSON.stringify(row).toLowerCase().includes(query.toLowerCase());
    const rowStatus = row.status === undefined ? (row.is_active ? "ONLINE" : "OFFLINE") : String(row.status);
    return matchesQuery && (status === "ALL" || rowStatus === status);
  }), [allRecords, query, status]);
  const visible = filtered.slice((page - 1) * 8, page * 8);
  const totalUpdates = data.updates.length;
  const verified = data.updates.filter((row) => ["VERIFIED", "AGGREGATED"].includes(String(row.status))).length;
  const aggregatedCount = data.updates.filter((row) => row.status === "AGGREGATED").length;
  const activeClients = data.clients.filter((row) => row.is_active).length;
  const confirmed = data.transactions.filter((row) => row.status === "CONFIRMED").length;
  const activeRound = data.rounds.find((row) => row.status === "ACTIVE");

  if (authRequired) {
    return (
      <div className="console-shell">
        <header className="console-header">
          <div>
            <p className="eyebrow">OPERATIONS</p>
            <h1>Session expired</h1>
            <p className="muted">Redirecting you to the sign-in page…</p>
          </div>
        </header>
        <div className="panel max-w-md space-y-4 p-7">
          <p className="text-sm text-[#64748b]">
            If you are not redirected automatically, use the button below to sign in again.
          </p>
          <a href="/login" className="button w-full">Go to sign in</a>
        </div>
      </div>
    );
  }

  return (
    <div className="console-shell">
      <header className="console-header">
        <div>
          <p className="eyebrow">OPERATIONS</p>
          <h1>Federation control room</h1>
          <p className="muted">Monitor training, verification, artifacts, and ledger convergence from one persisted view.</p>
        </div>
        <div className="header-actions">
          <span className="live-pill">
            <span /> Live · {Math.round(refreshIntervalMs / 1000)}s
          </span>
          <button className="button button-secondary" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} className={loading ? "spin" : ""} aria-hidden="true" /> Refresh
          </button>
        </div>
      </header>

      <div className="toolbar">
        <label htmlFor="federation">Federation</label>
        <select
          id="federation"
          className="console-select"
          value={selectedFederation}
          onChange={(event) => setSelectedFederation(event.target.value)}
        >
          <option value="">No federation selected</option>
          {federations.map((item) => (
            <option key={String(item.id)} value={String(item.id)}>
              {text(item.name, String(item.id))}
            </option>
          ))}
        </select>
        <span className="toolbar-meta">
          {activeFederation ? `${text(activeFederation.status)} · ${text(activeFederation.id)}` : "Waiting for federation data"}
          {lastUpdated ? ` · Updated ${lastUpdated.toLocaleTimeString()}` : ""}
        </span>
      </div>

      {error && (
        <div role="alert" className="error-banner">
          <CircleAlert size={18} aria-hidden="true" />
          <span>{error}</span>
          <button type="button" onClick={() => void load()}>Retry</button>
        </div>
      )}

      {!loading && !federations.length && !error && (
        <div className="empty-state page-empty">
          <Database size={28} aria-hidden="true" />
          <strong>No federation has been initialized</strong>
          <span>Create a federation through the API, then refresh this console.</span>
        </div>
      )}

      <section className="metrics-grid">
        <Metric label="Federation health" value={activeFederation ? text(activeFederation.status) : "WAITING"} detail={activeFederation ? "Control plane status" : "No active federation"} icon={Activity} tone="tone-blue" />
        <Metric label="Active round" value={activeRound ? `#${text(activeRound.round_number)}` : "—"} detail={activeRound ? "In progress" : "No round in progress"} icon={Clock3} tone="tone-purple" />
        <Metric label="Online clients" value={`${activeClients}/${data.clients.length}`} detail="Heartbeat availability" icon={Users} tone="tone-green" />
        <Metric label="Verified updates" value={`${verified}/${totalUpdates}`} detail="Verified or aggregated" icon={ShieldCheck} tone="tone-amber" />
        <Metric label="Ledger confirmed" value={`${confirmed}/${data.transactions.length}`} detail="Blockchain transactions" icon={CheckCircle2} tone="tone-cyan" />
      </section>

      <nav className="tabs" aria-label="Console views">
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            aria-pressed={tab === item.id}
            className={tab === item.id ? "tab active" : "tab"}
            onClick={() => setTab(item.id)}
          >
            {item.label}
            <span>{item.id === "overview" ? data.updates.length : item.id === "blockchain" ? data.transactions.length : (data[item.id]?.length || 0)}</span>
          </button>
        ))}
      </nav>

      <section className="panel">
        <div className="panel-heading">
          <div>
            <h2>{tabs.find((item) => item.id === tab)?.label}</h2>
            <p className="muted">Click a row for full details</p>
          </div>
          {tab !== "overview" && (
            <div className="filters">
              <div className="search">
                <Search size={15} aria-hidden="true" />
                <input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="Search records"
                  aria-label="Search records"
                />
              </div>
              <select
                className="console-select"
                value={status}
                onChange={(event) => setStatus(event.target.value)}
                aria-label="Filter by status"
              >
                <option value="ALL">All statuses</option>
                {["ACTIVE", "ONLINE", "VERIFIED", "AGGREGATED", "CONFIRMED", "PENDING", "REJECTED", "FAILED", "OFFLINE"].map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </div>
          )}
        </div>

        {loading ? (
          <div role="status" aria-live="polite" className="loading-state">
            <RefreshCw className="spin" size={20} aria-hidden="true" />
            <span>Loading control-plane data…</span>
          </div>
        ) : tab === "overview" ? (
          <div className="overview-grid">
            <div className="overview-card">
              <div className="overview-card-title">
                <h3>Recent updates</h3>
              </div>
              <Table
                columns={[
                  { key: "id", label: "Update", mono: true },
                  { key: "client_id", label: "Client", mono: true },
                  { key: "status", label: "Verification" },
                  { key: "artifact_hash", label: "Artifact hash", mono: true },
                ]}
                rows={data.updates.slice(0, 8)}
                onSelect={setSelected}
              />
            </div>
            <div className="overview-card">
              <div className="overview-card-title">
                <h3>Aggregation pipeline</h3>
              </div>
              <div className="pipeline">
                <div className="pipeline-step">
                  <span className={totalUpdates > 0 ? "pipeline-dot done" : "pipeline-dot"} />
                  Submitted <strong>{totalUpdates}</strong>
                </div>
                <div className="pipeline-step">
                  <span className={verified > 0 ? "pipeline-dot done" : "pipeline-dot"} />
                  Verified <strong>{verified}</strong>
                </div>
                <div className="pipeline-step">
                  <span className={aggregatedCount > 0 ? "pipeline-dot done" : "pipeline-dot"} />
                  Aggregated <strong>{aggregatedCount}</strong>
                </div>
                <div className="pipeline-step">
                  <span className={data.artifacts.length > 0 ? "pipeline-dot done" : "pipeline-dot"} />
                  Artifacts <strong>{data.artifacts.length}</strong>
                </div>
              </div>
            </div>
          </div>
        ) : (
          <>
            <Table
              columns={
                tab === "rounds"
                  ? [
                      { key: "id", label: "Round", mono: true },
                      { key: "round_number", label: "Number" },
                      { key: "status", label: "Status" },
                      { key: "model_version", label: "Model" },
                    ]
                  : tab === "clients"
                    ? [
                        { key: "id", label: "Client", mono: true },
                        { key: "is_active", label: "Heartbeat" },
                        { key: "last_seen_at", label: "Last seen", isDate: true },
                        { key: "registered_at", label: "Registered", isDate: true },
                      ]
                    : tab === "updates"
                      ? [
                          { key: "id", label: "Update", mono: true },
                          { key: "client_id", label: "Client", mono: true },
                          { key: "status", label: "Status" },
                          { key: "num_examples", label: "Examples" },
                          { key: "artifact_hash", label: "Artifact hash", mono: true },
                        ]
                      : tab === "artifacts"
                        ? [
                            { key: "id", label: "Artifact", mono: true },
                            { key: "model_version", label: "Model" },
                            { key: "sha256_hash", label: "SHA-256", mono: true },
                            { key: "uri", label: "CID / URI", mono: true },
                          ]
                        : [
                            { key: "contract_name", label: "Contract" },
                            { key: "function_name", label: "Function" },
                            { key: "status", label: "Status" },
                            { key: "tx_hash", label: "Transaction", mono: true },
                            { key: "created_at", label: "Created", isDate: true },
                          ]
              }
              rows={visible}
              onSelect={setSelected}
            />
            <nav className="pagination" aria-label="Pagination">
              <span>Page {page} of {Math.max(1, Math.ceil(filtered.length / 8))}</span>
              <div>
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={page === 1}
                  onClick={() => setPage((current) => current - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={page * 8 >= filtered.length}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next
                </button>
              </div>
            </nav>
          </>
        )}
      </section>

      {selected && (
        <>
          <div className="drawer-backdrop" onClick={() => setSelected(null)} aria-hidden="true" />
          <aside className="detail-drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">
            <div className="drawer-heading">
              <div className="min-w-0">
                <p className="eyebrow">RECORD DETAIL</p>
                <h2 id="drawer-title">{text(selected.id || selected.update_id || selected.tx_hash)}</h2>
              </div>
              <button
                ref={closeButtonRef}
                type="button"
                className="drawer-close"
                aria-label="Close detail panel"
                onClick={() => setSelected(null)}
              >
                ×
              </button>
            </div>
            <div className="drawer-body">
              <dl className="drawer-list">
                {Object.entries(selected)
                  .filter(([key]) => {
                    const headingKey = selected.id
                      ? "id"
                      : selected.update_id
                        ? "update_id"
                        : selected.tx_hash
                          ? "tx_hash"
                          : null;
                    return key !== headingKey;
                  })
                  .map(([key, value]) => {
                    const isObj = typeof value === "object" && value !== null;
                    const isMono = isObj || key.includes("hash") || key.includes("uri") || key.includes("signature") || key.includes("root") || key === "id" || key.endsWith("_id");
                    return (
                      <div key={key} className="drawer-item">
                        <dt>{key.replaceAll("_", " ")}</dt>
                        <dd className={isMono ? "drawer-code" : undefined}>
                          {isObj ? JSON.stringify(value, null, 2) : text(value)}
                        </dd>
                      </div>
                    );
                  })}
              </dl>
            </div>
          </aside>
        </>
      )}
    </div>
  );
}
