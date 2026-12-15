import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100
const PICK_SIZE = 100; // beneficiaries and items offered in the form

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

// Distributions. Field officers ("sign_distribution") create, complete, cancel
// and sign their own. Admin and auditor read and verify only
// ("verify_distribution_signature"). The server enforces both.
export default function Distributions() {
  const { user } = useAuth();
  const canSign = hasCapability(user, "sign_distribution");
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const [reload, setReload] = useState(0);
  const [list, setList] = useState({ loading: true });
  const [choices, setChoices] = useState({ beneficiaries: [], items: [] });
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    let cancelled = false;
    setList({ loading: true });
    const query = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (status) query.set("status", status);
    apiFetch(`/distributions?${query}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, status, reload]);

  // Choices for the form and names for the table. Reloaded after each change
  // so the stock figures stay current. A failure here only empties the lists.
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      canSign
        ? apiFetch(`/beneficiaries?status=active&page=1&page_size=${PICK_SIZE}`).catch(() => ({ items: [] }))
        : { items: [] },
      apiFetch(`/items?status=active&page=1&page_size=${PICK_SIZE}`).catch(() => ({ items: [] })),
    ]).then(([b, i]) => !cancelled && setChoices({ beneficiaries: b.items ?? [], items: i.items ?? [] }));
    return () => {
      cancelled = true;
    };
  }, [reload, canSign]);

  if (list.error?.status === 403) return <Forbidden />;

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const itemName = Object.fromEntries(choices.items.map((i) => [i.id, `${i.name} (${i.unit})`]));
  const personName = Object.fromEntries(choices.beneficiaries.map((b) => [b.id, b.full_name]));
  const done = (message) => {
    setNotice(message);
    setReload((n) => n + 1);
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-slate-800">Distributions</h1>
      <p className="max-w-3xl text-sm text-slate-600">
        {canSign
          ? "Create a draft, complete it when the goods are handed over (this takes them out of stock), then sign the acknowledgment."
          : "Check the signed acknowledgments of distributions. Beneficiaries are shown by number only."}
      </p>

      {canSign && (
        <CreateForm
          beneficiaries={choices.beneficiaries}
          items={choices.items}
          onCreated={(d) => done(`Distribution #${d.id} saved as a draft.`)}
        />
      )}

      {notice && (
        <p role="status" className="max-w-3xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}

      <div className="max-w-xs">
        <label htmlFor="filter-status" className={label}>
          Filter by status
        </label>
        <select
          id="filter-status"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value);
            setPage(1);
          }}
          className={field}
        >
          <option value="">Any</option>
          <option value="draft">draft</option>
          <option value="completed">completed</option>
          <option value="signed">signed</option>
          <option value="cancelled">cancelled</option>
        </select>
      </div>

      {list.loading && <p className="text-slate-600">Loading distributions...</p>}
      {list.error && <ErrorAlert error={list.error} className="max-w-md" />}

      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  <th className="p-2">ID</th>
                  <th className="p-2">Beneficiary</th>
                  <th className="p-2">Items</th>
                  <th className="p-2">Status</th>
                  <th className="p-2">Created</th>
                  <th className="p-2">Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((d) => (
                  <tr key={d.id} className="border-t border-slate-200 align-top">
                    <td className="p-2">{d.id}</td>
                    <td className="p-2">
                      #{d.beneficiary_id}
                      {personName[d.beneficiary_id] ? ` ${personName[d.beneficiary_id]}` : ""}
                    </td>
                    <td className="p-2">
                      <ul>
                        {d.items.map((line) => (
                          <li key={line.item_id}>
                            {line.quantity} x {itemName[line.item_id] ?? `item #${line.item_id}`}
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td className="p-2">
                      {d.status === "signed" ? (
                        <span className="rounded bg-green-100 px-2 py-0.5 font-medium text-green-900">signed</span>
                      ) : (
                        d.status
                      )}
                      {d.cancel_reason ? ` (${d.cancel_reason})` : ""}
                    </td>
                    <td className="p-2">{new Date(d.created_at).toLocaleString()}</td>
                    <td className="p-2">
                      {canSign && d.status === "draft" && <DraftActions distribution={d} onDone={done} />}
                      {canSign && d.status === "completed" && <SignAction id={d.id} onDone={done} />}
                      {d.status === "signed" && <Signatures id={d.id} />}
                      {canSign && d.status === "signed" && <Correct distribution={d} items={choices.items} onDone={done} />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="mt-2 text-slate-600">No distributions to show.</p>}
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>
              Previous
            </button>
            <span>
              Page {page} of {pageCount} ({data.total} distributions)
            </span>
            <button onClick={() => setPage((p) => p + 1)} disabled={page >= pageCount} className={button}>
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// Complete asks for a second click, because it takes goods out of stock and
// cannot be undone from this page. Cancel needs a written reason.
function DraftActions({ distribution, onDone }) {
  const id = distribution.id;
  const [mode, setMode] = useState(null); // null | "confirm" | "cancel"
  const [reason, setReason] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function run(path, body, message) {
    setError(null);
    setPending(true);
    try {
      await apiFetch(`/distributions/${id}/${path}`, { method: "POST", body });
      setMode(null);
      onDone(message);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-2">
      {mode === null && (
        <div className="flex gap-2">
          <button className={button} onClick={() => setMode("confirm")} aria-label={`Complete distribution ${id}`}>
            Complete
          </button>
          <button className={button} onClick={() => setMode("cancel")} aria-label={`Cancel distribution ${id}`}>
            Cancel
          </button>
        </div>
      )}
      {mode === "confirm" && (
        <div className="flex flex-wrap items-center gap-2">
          <span>Take these items out of stock?</span>
          <button
            className="rounded bg-slate-800 px-3 py-1 text-white disabled:opacity-50"
            disabled={pending}
            onClick={() => run("complete", undefined, `Distribution #${id} completed; stock updated.`)}
          >
            Yes, complete #{id}
          </button>
          <button className={button} onClick={() => setMode(null)}>
            Back
          </button>
        </div>
      )}
      {mode === "cancel" && (
        <form
          className="flex flex-wrap items-end gap-2"
          aria-label={`Cancel distribution ${id} form`}
          onSubmit={(e) => {
            e.preventDefault();
            run("cancel", { reason: reason.trim() }, `Distribution #${id} cancelled.`);
          }}
        >
          <div>
            <label htmlFor={`cancel-reason-${id}`} className={label}>
              Reason (no personal details)
            </label>
            <input id={`cancel-reason-${id}`} type="text" required maxLength={255} value={reason}
              onChange={(e) => setReason(e.target.value)} className={field} />
          </div>
          <button type="submit" className={button} disabled={pending}>
            Cancel draft #{id}
          </button>
          <button type="button" className={button} onClick={() => setMode(null)}>
            Back
          </button>
        </form>
      )}
      <ErrorAlert error={error} />
    </div>
  );
}

// The password unlocks the officer's signing key on the server. It is kept only
// in this form's state and cleared after every attempt.
function SignAction({ id, onDone }) {
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      await apiFetch(`/distributions/${id}/sign`, { method: "POST", body: { password } });
      setPassword("");
      onDone(`Distribution #${id} signed.`);
    } catch (err) {
      setPassword("");
      setError(err);
    } finally {
      setPending(false);
    }
  }

  if (!open) {
    return (
      <button className={button} onClick={() => setOpen(true)} aria-label={`Sign distribution ${id}`}>
        Sign
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-2" aria-label={`Sign distribution ${id} form`}>
      <div>
        <label htmlFor={`sign-password-${id}`} className={label}>
          Your login password
        </label>
        <input id={`sign-password-${id}`} type="password" autoComplete="current-password" required maxLength={128}
          value={password} onChange={(e) => setPassword(e.target.value)} className={field} />
      </div>
      <button type="submit" className={button} disabled={pending}>
        {pending ? "Signing..." : `Sign #${id}`}
      </button>
      <button type="button" className={button} onClick={() => { setOpen(false); setPassword(""); setError(null); }}>
        Back
      </button>
      <ErrorAlert error={error} />
    </form>
  );
}

// Acknowledgment history of a signed distribution, each version verifiable.
function Signatures({ id }) {
  const [state, setState] = useState(null); // null | {loading} | {rows} | {error}

  async function show() {
    setState({ loading: true });
    try {
      setState({ rows: await apiFetch(`/distributions/${id}/acknowledgments`) });
    } catch (error) {
      setState({ error });
    }
  }

  if (!state) {
    return (
      <button className={button} onClick={show} aria-label={`Show signatures of distribution ${id}`}>
        Signatures
      </button>
    );
  }
  return (
    <div className="space-y-3">
      {state.loading && <p>Loading signatures...</p>}
      <ErrorAlert error={state.error} />
      {state.rows?.map((ack) => <Acknowledgment key={ack.id} ack={ack} />)}
      <button className={button} onClick={() => setState(null)}>
        Hide
      </button>
    </div>
  );
}

// One plain sentence per check: [passed, text when passed, text when failed].
function checks(r) {
  return [
    [r.signature_valid, "Signature matches the record", "Signature does not match the record"],
    [r.payload_hash_match, "Record is unchanged since signing", "Record has changed since signing"],
    [r.certificate_status === "valid", "Officer certificate is valid", `Officer certificate is ${r.certificate_status}`],
    [r.previous_version_linked, "Version history is intact", "Version history is broken"],
  ];
}

function Acknowledgment({ ack }) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function verify() {
    setError(null);
    setResult(null);
    setPending(true);
    try {
      setResult(await apiFetch(`/acknowledgments/${ack.id}/verify`, { method: "POST" }));
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-1">
      <p>
        Version {ack.version}, signed {new Date(ack.signed_at).toLocaleString()}
      </p>
      <p className="break-all text-xs text-slate-500">Certificate {ack.certificate_serial}</p>
      <button className={button} onClick={verify} disabled={pending} aria-label={`Verify version ${ack.version}`}>
        Verify
      </button>
      {result && (
        <div role="status">
          <p className="font-semibold">
            {checks(result).every(([ok]) => ok) ? "All checks passed" : "Verification failed"}
          </p>
          <ul>
            {checks(result).map(([ok, good, bad]) => (
              <li key={good} className={ok ? "text-green-800" : "text-red-800"}>
                {ok ? good : bad}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ErrorAlert error={error} />
    </div>
  );
}

// A correction signs a NEW version; the earlier one is kept. The list sent is the
// complete corrected one, so quantity 0 takes an item off.
function Correct({ distribution, items, onDone }) {
  const id = distribution.id;
  const [open, setOpen] = useState(false);
  const [quantities, setQuantities] = useState({});
  const [extra, setExtra] = useState({ item_id: "", quantity: "" });
  const [reason, setReason] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);
  const names = Object.fromEntries(items.map((i) => [i.id, i.name]));
  const used = new Set(distribution.items.map((li) => li.item_id));

  function start() {
    setQuantities(Object.fromEntries(distribution.items.map((li) => [li.item_id, String(li.quantity)])));
    setExtra({ item_id: "", quantity: "" });
    setReason("");
    setPassword("");
    setError(null);
    setOpen(true);
  }

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const lines = distribution.items.map((li) => ({ item_id: li.item_id, quantity: Number(quantities[li.item_id]) }));
    if (extra.item_id) lines.push({ item_id: Number(extra.item_id), quantity: Number(extra.quantity) });
    try {
      const ack = await apiFetch(`/distributions/${id}/corrections`, {
        method: "POST",
        body: { items: lines.filter((li) => li.quantity > 0), correction_reason: reason, password },
      });
      setOpen(false);
      onDone(`Distribution #${id} corrected (version ${ack.version}).`);
    } catch (err) {
      setError(err);
    } finally {
      setPassword("");
      setPending(false);
    }
  }

  if (!open) {
    return (
      <button className={button} onClick={start} aria-label={`Correct distribution ${id}`}>
        Correct
      </button>
    );
  }
  return (
    <form onSubmit={submit} className="space-y-2" aria-label={`Correct distribution ${id} form`}>
      {distribution.items.map((li) => (
        <div key={li.item_id}>
          <label htmlFor={`fix-${id}-${li.item_id}`} className={label}>
            {names[li.item_id] ?? `Item ${li.item_id}`} (0 removes it)
          </label>
          <input id={`fix-${id}-${li.item_id}`} type="number" min="0" step="1" required className={field}
            value={quantities[li.item_id] ?? ""}
            onChange={(e) => setQuantities((q) => ({ ...q, [li.item_id]: e.target.value }))} />
        </div>
      ))}
      <label htmlFor={`add-item-${id}`} className={label}>Add another item (optional)</label>
      <select id={`add-item-${id}`} className={field} value={extra.item_id}
        onChange={(e) => setExtra((x) => ({ ...x, item_id: e.target.value }))}>
        <option value="">None</option>
        {items.filter((i) => !used.has(i.id)).map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
      </select>
      {extra.item_id && (
        <>
          <label htmlFor={`add-qty-${id}`} className={label}>Quantity to add</label>
          <input id={`add-qty-${id}`} type="number" min="1" step="1" required className={field} value={extra.quantity}
            onChange={(e) => setExtra((x) => ({ ...x, quantity: e.target.value }))} />
        </>
      )}
      <label htmlFor={`fix-reason-${id}`} className={label}>Reason for the correction</label>
      <input id={`fix-reason-${id}`} required maxLength={255} className={field} value={reason}
        onChange={(e) => setReason(e.target.value)} />
      <label htmlFor={`fix-password-${id}`} className={label}>Your login password</label>
      <input id={`fix-password-${id}`} type="password" autoComplete="current-password" required maxLength={128}
        className={field} value={password} onChange={(e) => setPassword(e.target.value)} />
      <ErrorAlert error={error} />
      <div className="flex gap-2">
        <button type="submit" className={button} disabled={pending}>
          {pending ? "Saving..." : "Save correction"}
        </button>
        <button type="button" className={button} onClick={() => setOpen(false)}>Back</button>
      </div>
    </form>
  );
}

function CreateForm({ beneficiaries, items, onCreated }) {
  const emptyLine = () => ({ itemId: "", quantity: "1" });
  const [beneficiaryId, setBeneficiaryId] = useState("");
  const [lines, setLines] = useState([emptyLine()]);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  const setLine = (index, key) => (e) =>
    setLines((all) => all.map((line, i) => (i === index ? { ...line, [key]: e.target.value } : line)));

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = {
      beneficiary_id: Number(beneficiaryId),
      items: lines.map((line) => ({ item_id: Number(line.itemId), quantity: Number(line.quantity) })),
    };
    try {
      const created = await apiFetch("/distributions", { method: "POST", body });
      setBeneficiaryId("");
      setLines([emptyLine()]);
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="w-full max-w-xl rounded bg-white p-4 shadow" aria-labelledby="create-heading">
      <h2 id="create-heading" className="mb-3 text-lg font-semibold text-slate-800">
        New distribution
      </h2>
      <ErrorAlert error={error} className="mb-3" />
      <label htmlFor="dis-beneficiary" className={label}>
        Beneficiary
      </label>
      <select id="dis-beneficiary" required value={beneficiaryId}
        onChange={(e) => setBeneficiaryId(e.target.value)} className={`${field} mb-3`}>
        <option value="">Choose a beneficiary</option>
        {beneficiaries.map((b) => (
          <option key={b.id} value={b.id}>
            #{b.id} {b.full_name ?? ""} ({b.region})
          </option>
        ))}
      </select>

      {lines.map((line, index) => (
        <div key={index} className="mb-3 flex items-end gap-2">
          <div className="flex-1">
            <label htmlFor={`dis-item-${index}`} className={label}>
              Item {index + 1}
            </label>
            <select id={`dis-item-${index}`} required value={line.itemId} onChange={setLine(index, "itemId")}
              className={field}>
              <option value="">Choose an item</option>
              {items.map((i) => (
                <option key={i.id} value={i.id}>
                  {i.name} ({i.quantity_on_hand} {i.unit} in stock)
                </option>
              ))}
            </select>
          </div>
          <div className="w-28">
            <label htmlFor={`dis-qty-${index}`} className={label}>
              Quantity {index + 1}
            </label>
            <input id={`dis-qty-${index}`} type="number" min={1} step={1} required value={line.quantity}
              onChange={setLine(index, "quantity")} className={field} />
          </div>
          {lines.length > 1 && (
            <button type="button" className={button} aria-label={`Remove item ${index + 1}`}
              onClick={() => setLines((all) => all.filter((_, i) => i !== index))}>
              Remove
            </button>
          )}
        </div>
      ))}

      <div className="flex gap-3">
        <button type="button" className={button} onClick={() => setLines((all) => [...all, emptyLine()])}>
          Add item
        </button>
        <button type="submit" disabled={pending} className="rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
          {pending ? "Saving..." : "Save draft"}
        </button>
      </div>
    </form>
  );
}
