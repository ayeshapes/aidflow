import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";

// Backups (needs "manage_backups": admin). A test restore goes into a throwaway
// database and never changes the live one.
export default function Backups() {
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [list, setList] = useState({ loading: true });
  const [busy, setBusy] = useState(null); // text while a request runs
  const [outcome, setOutcome] = useState(null); // { title, ok, lines }
  const [error, setError] = useState(null);
  const [confirmId, setConfirmId] = useState(null);
  const [typed, setTyped] = useState(""); // filename typed to confirm a test restore

  useEffect(() => {
    let cancelled = false;
    apiFetch(`/backups?page=${page}&page_size=20`)
      .then((data) => !cancelled && setList({ data }))
      .catch((err) => !cancelled && setList({ error: err }));
    return () => {
      cancelled = true;
    };
  }, [page, reload]);

  if (list.error?.status === 403) return <Forbidden />;

  async function run(text, path, body, describe) {
    setBusy(text);
    setError(null);
    setOutcome(null);
    setConfirmId(null);
    setTyped("");
    try {
      setOutcome(describe(await apiFetch(path, { method: "POST", body })));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
      setReload((n) => n + 1);
    }
  }

  const create = () =>
    run("Creating the backup...", "/backups", undefined, (b) => ({
      title: b.status === "completed" ? `Backup #${b.id} created` : `Backup #${b.id} failed`,
      ok: b.status === "completed",
      lines: [b.error ?? b.filename],
    }));

  const verify = (b) =>
    run(`Verifying backup #${b.id}...`, `/backups/${b.id}/verify`, undefined, (r) => ({
      title: r.ok ? `Backup #${b.id} passed verification` : `Backup #${b.id} failed verification`,
      ok: r.ok,
      lines: r.ok ? ["The file is unchanged and decrypts with the current key."] : [r.error],
    }));

  const restore = (b) =>
    run(`Test-restoring backup #${b.id}...`, `/backups/${b.id}/restore`, { confirm: b.filename }, (r) => ({
      title: r.ok ? `Test restore of backup #${b.id} passed` : `Test restore of backup #${b.id} failed`,
      ok: r.ok,
      lines: [
        r.error,
        r.rows_expected !== undefined && `Rows restored: ${r.rows_restored} of ${r.rows_expected}`,
        r.audit_chain_valid !== undefined && `Audit chain: ${r.audit_chain_valid ? "intact" : "broken"}`,
        `Total time: ${r.total_seconds} s`,
        ...Object.entries(r.steps_seconds).map(([name, s]) => `${name}: ${s} s`),
      ].filter(Boolean),
    }));

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / 20)) : 1;

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold text-slate-800">Backups</h1>
      <p className="max-w-3xl text-sm text-slate-600">
        Backups are encrypted. A test restore loads one into a temporary database, compares it, then deletes that
        database. Your live data is not replaced.
      </p>
      <button onClick={create} disabled={busy !== null} className="rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        Create backup
      </button>
      {busy && <p className="text-slate-600">{busy}</p>}
      <ErrorAlert error={error} className="max-w-md" />
      {outcome && (
        <div role="status" className={`max-w-3xl rounded border p-3 ${outcome.ok ? "border-green-300 bg-green-50 text-green-900" : "border-red-300 bg-red-50 text-red-900"}`}>
          <p className="font-semibold">{outcome.title}</p>
          <ul>
            {outcome.lines.map((line) => (
              <li key={line} className="break-all">{line}</li>
            ))}
          </ul>
        </div>
      )}
      {list.loading && <p className="text-slate-600">Loading backups...</p>}
      <ErrorAlert error={list.error} className="max-w-md" />
      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-5xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  <th className="p-2">ID</th>
                  <th className="p-2">File</th>
                  <th className="p-2">Status</th>
                  <th className="p-2">Size</th>
                  <th className="p-2">Created</th>
                  <th className="p-2">Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((b) => (
                  <tr key={b.id} className="border-t border-slate-200 align-top">
                    <td className="p-2">{b.id}</td>
                    <td className="p-2 break-all">{b.filename}</td>
                    <td className="p-2">{b.status}{b.error ? ` (${b.error})` : ""}</td>
                    <td className="p-2">{b.size_bytes ? `${Math.ceil(b.size_bytes / 1024)} KB` : ""}</td>
                    <td className="p-2">{new Date(b.created_at).toLocaleString()}</td>
                    <td className="p-2">
                      {b.status === "completed" && (
                        <div className="flex flex-wrap gap-2">
                          <button className={button} disabled={busy !== null} onClick={() => verify(b)} aria-label={`Verify backup ${b.id}`}>
                            Verify
                          </button>
                          {confirmId === b.id ? (
                            <div className="flex flex-col gap-1">
                              <label htmlFor={`confirm-${b.id}`} className="text-xs text-slate-600">
                                Type the file name to confirm
                              </label>
                              <input
                                id={`confirm-${b.id}`}
                                value={typed}
                                onChange={(e) => setTyped(e.target.value)}
                                autoComplete="off"
                                className="rounded border border-slate-300 p-1 text-xs"
                              />
                              <div className="flex gap-2">
                                <button className={button} disabled={typed !== b.filename || busy !== null} onClick={() => restore(b)}>
                                  Yes, test-restore #{b.id}
                                </button>
                                <button className={button} onClick={() => { setConfirmId(null); setTyped(""); }}>Cancel</button>
                              </div>
                            </div>
                          ) : (
                            <button className={button} disabled={busy !== null} onClick={() => setConfirmId(b.id)} aria-label={`Test restore backup ${b.id}`}>
                              Test restore
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="mt-2 text-slate-600">No backups yet.</p>}
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>Previous</button>
            <span>Page {page} of {pageCount}</span>
            <button onClick={() => setPage((p) => p + 1)} disabled={page >= pageCount} className={button}>Next</button>
          </div>
        </div>
      )}
    </div>
  );
}
