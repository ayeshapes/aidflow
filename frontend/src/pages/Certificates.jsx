import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const REASONS = ["unspecified", "key_compromise", "affiliation_changed", "superseded", "cessation_of_operation"];

// Certificates (needs "view_certificates"; a field officer sees only their own).
// Revoking needs "revoke_certificates" (admin) and cannot be undone.
export default function Certificates() {
  const { user } = useAuth();
  const canRevoke = hasCapability(user, "revoke_certificates");
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [list, setList] = useState({ loading: true });
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch(`/certificates?page=${page}&page_size=20`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, reload]);

  if (list.error?.status === 403) return <Forbidden />;

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / 20)) : 1;
  const day = (value) => new Date(value).toLocaleDateString();

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold text-slate-800">Certificates</h1>
      <p className="max-w-3xl text-sm text-slate-600">
        Officer signing certificates. New ones are issued by script and registered on the server.
      </p>
      {notice && (
        <p role="status" className="max-w-3xl rounded border border-green-300 bg-green-50 p-3 text-green-900">{notice}</p>
      )}
      {list.loading && <p className="text-slate-600">Loading certificates...</p>}
      <ErrorAlert error={list.error} className="max-w-md" />
      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  {["Name", "User", "Serial and fingerprint", "Valid", "Status", "Actions"].map((h) => (
                    <th key={h} className="p-2">{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((c) => (
                  <tr key={c.serial} className="border-t border-slate-200 align-top">
                    <td className="p-2">{c.subject_cn}</td>
                    <td className="p-2">#{c.user_id}</td>
                    <td className="max-w-sm break-all p-2 text-xs">
                      {c.serial}
                      <br />
                      SHA-256 {c.fingerprint_sha256}
                    </td>
                    <td className="p-2">{day(c.not_before)} to {day(c.not_after)}</td>
                    <td className="p-2">
                      {c.status}
                      {c.revocation_reason ? ` (${c.revocation_reason})` : ""}
                    </td>
                    <td className="p-2">
                      {canRevoke && c.status === "active" && (
                        <Revoke
                          cert={c}
                          onDone={() => {
                            setNotice(`Certificate of ${c.subject_cn} revoked.`);
                            setReload((n) => n + 1);
                          }}
                        />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="mt-2 text-slate-600">No certificates to show.</p>}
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

function Revoke({ cert, onDone }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("unspecified");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      await apiFetch(`/certificates/${cert.serial}/revoke`, { method: "POST", body: { reason } });
      onDone();
    } catch (err) {
      setError(err);
      setPending(false);
    }
  }

  if (!open) {
    return (
      <button className={button} onClick={() => setOpen(true)} aria-label={`Revoke certificate of ${cert.subject_cn}`}>
        Revoke
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-2">
      <p className="text-red-800">Revoking is permanent.</p>
      <label htmlFor={`reason-${cert.serial}`} className="block">Reason</label>
      <select id={`reason-${cert.serial}`} value={reason} onChange={(e) => setReason(e.target.value)} className="rounded border border-slate-300 p-1">
        {REASONS.map((r) => <option key={r} value={r}>{r}</option>)}
      </select>
      <div className="flex gap-2">
        <button type="submit" className={button} disabled={pending}>Yes, revoke</button>
        <button type="button" className={button} onClick={() => setOpen(false)}>Back</button>
      </div>
      <ErrorAlert error={error} />
    </form>
  );
}
