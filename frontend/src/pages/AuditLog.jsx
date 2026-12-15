import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

// Audit log (needs "view_audit_log": admin, auditor). Read only: entries are
// written by the server and chained by hash.
export default function AuditLog() {
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState({ action: "", outcome: "", actor: "", from: "", to: "" });
  const [reload, setReload] = useState(0);
  const [list, setList] = useState({ loading: true });
  const [check, setCheck] = useState(null); // null | {pending} | {result} | {error}

  useEffect(() => {
    let cancelled = false;
    const query = new URLSearchParams({ page: String(page), page_size: "20" });
    if (filters.action.trim()) query.set("action", filters.action.trim());
    if (filters.outcome) query.set("outcome", filters.outcome);
    if (Number(filters.actor) >= 1) query.set("actor_id", filters.actor);
    // Whole days in the viewer's own time zone.
    if (filters.from) query.set("from", new Date(`${filters.from}T00:00:00`).toISOString());
    if (filters.to) query.set("to", new Date(`${filters.to}T23:59:59.999`).toISOString());
    apiFetch(`/audit-logs?${query}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, filters, reload]);

  if (list.error?.status === 403) return <Forbidden />;

  const setFilter = (key) => (e) => {
    setFilters((f) => ({ ...f, [key]: e.target.value }));
    setPage(1);
  };

  async function verify() {
    setCheck({ pending: true });
    try {
      setCheck({ result: await apiFetch("/audit-logs/verify", { method: "POST" }) });
      setReload((n) => n + 1);
    } catch (error) {
      setCheck({ error });
    }
  }

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / 20)) : 1;
  const result = check?.result;

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold text-slate-800">Audit log</h1>
      <p className="max-w-3xl text-sm text-slate-600">
        Every important action, newest first. Each entry is linked to the one before it, so a change can be detected.
      </p>
      <button onClick={verify} disabled={check?.pending} className="rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        Verify chain
      </button>
      <ErrorAlert error={check?.error} className="max-w-md" />
      {result && (
        <p role="status" className={`max-w-3xl break-all rounded border p-3 ${result.valid ? "border-green-300 bg-green-50 text-green-900" : "border-red-300 bg-red-50 text-red-900"}`}>
          {result.valid
            ? `Chain intact: ${result.checked} entries checked. Last hash ${result.head_hash}`
            : `Chain broken at entry #${result.first_bad_id}.`}
        </p>
      )}
      <div className="flex max-w-4xl flex-wrap gap-3">
        <div className="flex-1">
          <label htmlFor="audit-action" className={label}>Action (exact name)</label>
          <input id="audit-action" value={filters.action} onChange={setFilter("action")} maxLength={50} className={field} />
        </div>
        <div className="w-40">
          <label htmlFor="audit-outcome" className={label}>Outcome</label>
          <select id="audit-outcome" value={filters.outcome} onChange={setFilter("outcome")} className={field}>
            <option value="">Any</option>
            <option value="success">success</option>
            <option value="failure">failure</option>
            <option value="denied">denied</option>
          </select>
        </div>
        <div className="w-32">
          <label htmlFor="audit-actor" className={label}>User number</label>
          <input id="audit-actor" type="number" min="1" step="1" value={filters.actor} onChange={setFilter("actor")} className={field} />
        </div>
        <div className="w-44">
          <label htmlFor="audit-from" className={label}>From date</label>
          <input id="audit-from" type="date" value={filters.from} onChange={setFilter("from")} className={field} />
        </div>
        <div className="w-44">
          <label htmlFor="audit-to" className={label}>To date</label>
          <input id="audit-to" type="date" value={filters.to} onChange={setFilter("to")} className={field} />
        </div>
      </div>
      {list.loading && <p className="text-slate-600">Loading entries...</p>}
      <ErrorAlert error={list.error} className="max-w-md" />
      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  {["ID", "Time", "User", "Action", "Target", "Outcome", "Details"].map((h) => (
                    <th key={h} className="p-2">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((e) => (
                  <tr key={e.id} className="border-t border-slate-200 align-top">
                    <td className="p-2">{e.id}</td>
                    <td className="p-2">{new Date(e.created_at).toLocaleString()}</td>
                    <td className="p-2">{e.actor_id === null ? "none" : `#${e.actor_id}`}</td>
                    <td className="p-2">{e.action}</td>
                    <td className="p-2">{e.target}</td>
                    <td className="p-2">{e.outcome}</td>
                    <td className="max-w-sm break-all p-2 text-xs">{e.details ? JSON.stringify(e.details) : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="mt-2 text-slate-600">No entries to show.</p>}
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>Previous</button>
            <span>Page {page} of {pageCount} ({data.total} entries)</span>
            <button onClick={() => setPage((p) => p + 1)} disabled={page >= pageCount} className={button}>Next</button>
          </div>
        </div>
      )}
    </div>
  );
}
