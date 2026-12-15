import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import { formatAmount } from "./Donations.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100
const MAX_LINES = 100; // the API allows 1-100 lines per purchase

// Receipt upload rules (D2). The browser checks only the size and the type the
// browser reports, to save a pointless upload; it never reads the file. The
// server checks again (magic bytes, streamed size) and is the authority.
export const RECEIPT_MAX_BYTES = 5 * 1024 * 1024;
export const RECEIPT_TYPES = Object.freeze(["application/pdf", "image/png", "image/jpeg"]);

// A clear sentence for each server error code a user can cause on this page or
// the inventory page. The server's own message is still shown by ErrorAlert.
export const CODE_MESSAGES = Object.freeze({
  STOCK_TOO_LOW: "Not enough stock: this would take the quantity on hand below zero, so nothing was changed.",
  FILE_TOO_LARGE: "The file is too large: a receipt can be at most 5 MB.",
  FILE_TYPE_NOT_ALLOWED: "This file type is not allowed: attach a PDF, PNG or JPEG.",
  FILE_CONTENT_MISMATCH: "The file's contents do not match its type: attach a real PDF, PNG or JPEG.",
  EMPTY_FILE: "The file is empty: choose the scanned receipt again.",
  PURCHASE_NOT_RECEIVABLE: "Only an ordered purchase can be received, and only once.",
  INVALID_STATE: "This action is not allowed in the purchase's current status.",
  DUPLICATE: "That value is already used (for example the reference number).",
  PURCHASE_NOT_FOUND: "That purchase does not exist.",
  SUPPLIER_NOT_FOUND: "That supplier does not exist.",
  ITEM_NOT_FOUND: "That item does not exist.",
  NOT_FOUND: "Not found.",
});

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const primary = "rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

// ErrorAlert (server message, status and code) plus the clear sentence for the code.
export function CodeErrorAlert({ error, className = "" }) {
  if (!error) return null;
  const explanation = CODE_MESSAGES[error.code];
  return (
    <div className={className}>
      <ErrorAlert error={error} />
      {explanation && <p className="mt-1 font-medium text-red-900">{explanation}</p>}
    </div>
  );
}

// Same shape as an ApiError, for problems found in the browser before upload.
const localError = (code, message) => ({ status: 0, code, message });

export function checkReceiptFile(file) {
  if (!file) return localError("NO_FILE", "Choose a file first.");
  if (!RECEIPT_TYPES.includes(file.type)) {
    return localError("FILE_TYPE_NOT_ALLOWED", "Checked in the browser before upload; nothing was sent.");
  }
  if (file.size > RECEIPT_MAX_BYTES) {
    return localError("FILE_TOO_LARGE", "Checked in the browser before upload; nothing was sent.");
  }
  return null;
}

// Loads one page of a list endpoint; bump `reload` to fetch the same page again.
function usePagedList(path, page, reload) {
  const [list, setList] = useState({ loading: true });
  useEffect(() => {
    let cancelled = false; // ignore a late answer for a page we already left
    setList({ loading: true });
    apiFetch(`${path}?page=${page}&page_size=${PAGE_SIZE}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [path, page, reload]);
  return [list, setList];
}

function Pager({ page, total, noun, onPage }) {
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  return (
    <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
      <button onClick={() => onPage(page - 1)} disabled={page <= 1} className={button}>
        Previous
      </button>
      <span>
        Page {page} of {pageCount} ({total} {noun})
      </span>
      <button onClick={() => onPage(page + 1)} disabled={page >= pageCount} className={button}>
        Next
      </button>
    </div>
  );
}

const formatSize = (bytes) => (bytes >= 1024 * 1024 ? `${(bytes / 1048576).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`);

// Purchases (needs "view_purchases"). Creating, ordering, cancelling and
// attaching receipts need "manage_procurement"; receiving needs
// "record_stock_movements"; verifying a receipt needs "verify_receipt_hash".
// Controls are hidden for roles without them, but the server decides.
export default function Purchases() {
  const { user } = useAuth();
  const canManage = hasCapability(user, "manage_procurement");
  const canReceive = hasCapability(user, "record_stock_movements");
  const canVerify = hasCapability(user, "verify_receipt_hash");
  const hasActions = canManage || canReceive;

  const [pageNo, setPageNo] = useState(1);
  const [reload, setReload] = useState(0);
  const [purchases, setPurchases] = usePagedList("/purchases", pageNo, reload);

  const [notice, setNotice] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [cancelId, setCancelId] = useState(null); // purchase whose cancel is being confirmed
  const [reason, setReason] = useState("");
  const [uploadId, setUploadId] = useState(null); // purchase whose receipt form is open
  // Receipts uploaded on this page (there is no receipt list endpoint yet).
  const [receipts, setReceipts] = useState([]);

  if (purchases.error?.status === 403) return <Forbidden />;

  function start() {
    setActionError(null);
    setNotice(null);
  }

  function replaceRow(updated) {
    setPurchases((l) =>
      l.data ? { data: { ...l.data, items: l.data.items.map((p) => (p.id === updated.id ? updated : p)) } } : l
    );
  }

  async function act(purchase, path, body, done) {
    start();
    setBusyId(purchase.id);
    try {
      const updated = await apiFetch(`/purchases/${purchase.id}/${path}`, { method: "POST", body });
      replaceRow(updated);
      done?.();
      setNotice(`Purchase ${updated.reference_no} (#${updated.id}) is now ${updated.status}.`);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold text-slate-800">Purchases</h1>

      {notice && (
        <p role="status" className="max-w-4xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}
      <CodeErrorAlert error={actionError} className="max-w-4xl" />

      {canManage && (
        <CreatePurchaseForm
          onCreated={(created) => {
            start();
            setNotice(`Draft purchase ${created.reference_no} (#${created.id}) created, total ${formatAmount(created.total_amount)} PKR.`);
            setReload((n) => n + 1);
          }}
        />
      )}

      <section aria-labelledby="purchases-heading" className="space-y-4">
        <h2 id="purchases-heading" className="text-xl font-semibold text-slate-800">
          Purchase orders
        </h2>
        {purchases.loading && <p className="text-slate-600">Loading purchases...</p>}
        {purchases.error && <ErrorAlert error={purchases.error} className="max-w-md" />}
        {purchases.data && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
                <thead className="bg-slate-200 text-slate-700">
                  <tr>
                    <th className="p-2">ID</th>
                    <th className="p-2">Reference</th>
                    <th className="p-2">Supplier ID</th>
                    <th className="p-2">Lines</th>
                    <th className="p-2">Total</th>
                    <th className="p-2">Ordered on</th>
                    <th className="p-2">Status</th>
                    <th className="p-2">Receipts</th>
                    {hasActions && <th className="p-2">Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {purchases.data.items.map((p) => (
                    <tr key={p.id} className="border-t border-slate-200 align-top">
                      <td className="p-2">#{p.id}</td>
                      <td className="p-2">{p.reference_no}</td>
                      <td className="p-2">{p.supplier_id}</td>
                      <td className="p-2">
                        <ul>
                          {(p.items ?? []).map((line) => (
                            <li key={line.item_id}>
                              item {line.item_id}: {line.quantity} × {formatAmount(line.unit_price)}
                            </li>
                          ))}
                        </ul>
                      </td>
                      <td className="p-2 text-right">{formatAmount(p.total_amount)} PKR</td>
                      <td className="p-2">{p.ordered_on ?? "-"}</td>
                      <td className="p-2">{p.status}</td>
                      <td className="p-2">
                        <PurchaseReceipts purchaseId={p.id} canVerify={canVerify} />
                      </td>
                      {hasActions && (
                        <td className="space-y-2 p-2">
                          <div className="flex flex-wrap gap-2">
                            {canManage && p.status === "draft" && (
                              <button
                                onClick={() => act(p, "order")}
                                disabled={busyId === p.id}
                                aria-label={`Order purchase #${p.id}`}
                                className={button}
                              >
                                Order
                              </button>
                            )}
                            {canReceive && p.status === "ordered" && (
                              <button
                                onClick={() => act(p, "receive")}
                                disabled={busyId === p.id}
                                aria-label={`Receive purchase #${p.id}`}
                                className={button}
                              >
                                Receive
                              </button>
                            )}
                            {canManage && ["draft", "ordered"].includes(p.status) && cancelId !== p.id && (
                              <button
                                onClick={() => {
                                  start();
                                  setCancelId(p.id);
                                  setReason("");
                                }}
                                aria-label={`Cancel purchase #${p.id}`}
                                className={button}
                              >
                                Cancel
                              </button>
                            )}
                            {canManage && p.status !== "cancelled" && uploadId !== p.id && (
                              <button
                                onClick={() => {
                                  start();
                                  setUploadId(p.id);
                                }}
                                aria-label={`Attach receipt to purchase #${p.id}`}
                                className={button}
                              >
                                Attach receipt
                              </button>
                            )}
                          </div>

                          {cancelId === p.id && (
                            <fieldset
                              aria-label={`Confirm cancelling purchase #${p.id}`}
                              className="space-y-2 rounded border border-amber-300 bg-amber-50 p-2"
                            >
                              <p className="text-amber-900">Cancel purchase #{p.id}? This cannot be undone.</p>
                              <label htmlFor={`cancel-reason-${p.id}`} className={label}>
                                Reason
                              </label>
                              <input
                                id={`cancel-reason-${p.id}`}
                                type="text"
                                maxLength={255}
                                value={reason}
                                onChange={(e) => setReason(e.target.value)}
                                className="w-full rounded border border-slate-300 p-1"
                              />
                              <div className="flex gap-2">
                                <button
                                  onClick={() => act(p, "cancel", { reason: reason.trim() }, () => setCancelId(null))}
                                  disabled={!reason.trim() || busyId === p.id}
                                  className={button}
                                >
                                  Confirm cancel
                                </button>
                                <button onClick={() => setCancelId(null)} disabled={busyId === p.id} className={button}>
                                  Keep purchase
                                </button>
                              </div>
                            </fieldset>
                          )}

                          {uploadId === p.id && (
                            <ReceiptUploadForm
                              purchase={p}
                              onClose={() => setUploadId(null)}
                              onUploaded={(receipt) => {
                                setUploadId(null);
                                setReceipts((list) => [receipt, ...list]);
                                start();
                                setNotice(`Receipt #${receipt.id} attached to purchase #${receipt.purchase_id}.`);
                              }}
                            />
                          )}
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={pageNo} total={purchases.data.total} noun="purchases" onPage={setPageNo} />
          </div>
        )}
      </section>

      {(canVerify || receipts.length > 0) && (
        <section aria-labelledby="receipts-heading" className="space-y-4">
          <h2 id="receipts-heading" className="text-xl font-semibold text-slate-800">
            Receipts
          </h2>
          {receipts.length > 0 && (
            <ReceiptsTable receipts={receipts} canVerify={canVerify} />
          )}
          {canVerify && <VerifyByIdForm />}
        </section>
      )}
    </div>
  );
}

function ReceiptUploadForm({ purchase, onClose, onUploaded }) {
  const [file, setFile] = useState(null);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);
  const inputId = `receipt-file-${purchase.id}`;

  async function upload(event) {
    event.preventDefault();
    const problem = checkReceiptFile(file);
    setError(problem);
    if (problem) return;
    const form = new FormData();
    form.append("file", file);
    setPending(true);
    try {
      onUploaded(await apiFetch(`/purchases/${purchase.id}/receipts`, { method: "POST", body: form }));
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form
      onSubmit={upload}
      aria-label={`Upload receipt for purchase #${purchase.id}`}
      className="space-y-2 rounded border border-slate-300 bg-slate-50 p-2"
    >
      <label htmlFor={inputId} className={label}>
        Receipt file (PDF, PNG or JPEG, max 5 MB)
      </label>
      <input
        id={inputId}
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
        onChange={(e) => {
          setError(null);
          setFile(e.target.files?.[0] ?? null);
        }}
      />
      <CodeErrorAlert error={error} />
      <div className="flex gap-2">
        <button type="submit" disabled={pending || !file} className={button}>
          {pending ? "Uploading..." : "Upload"}
        </button>
        <button type="button" onClick={onClose} disabled={pending} className={button}>
          Close
        </button>
      </div>
    </form>
  );
}

// Every receipt stored for one purchase, with the last check the server recorded.
function PurchaseReceipts({ purchaseId, canVerify }) {
  const [state, setState] = useState(null); // null | {loading} | {rows} | {error}

  async function load() {
    try {
      setState({ rows: await apiFetch(`/purchases/${purchaseId}/receipts`) });
    } catch (error) {
      setState({ error });
    }
  }

  if (!state) {
    return (
      <button className={button} onClick={() => { setState({ loading: true }); load(); }}
        aria-label={`Show receipts of purchase #${purchaseId}`}>
        Show
      </button>
    );
  }
  return (
    <div className="space-y-2">
      {state.loading && <p>Loading...</p>}
      <CodeErrorAlert error={state.error} />
      {state.rows?.length === 0 && <p>No receipts.</p>}
      {state.rows?.map((r) => (
        <div key={r.id} className="rounded border border-slate-200 p-2">
          <p className="break-all">R{r.id}: {r.original_filename}</p>
          <p className={r.last_verify && !r.last_verify.valid ? "font-semibold text-red-800" : "text-slate-600"}>
            {r.last_verify
              ? `${r.last_verify.valid ? "Valid" : "TAMPERED"} when checked ${new Date(r.last_verify.verified_at).toLocaleString()}`
              : "Never verified"}
          </p>
          {canVerify && (
            <button className={button} aria-label={`Check receipt R${r.id}`}
              onClick={async () => {
                try {
                  await apiFetch(`/receipts/${r.id}/verify`);
                  await load();
                } catch (error) {
                  setState({ error });
                }
              }}>
              Check now
            </button>
          )}
        </div>
      ))}
      <button className={button} onClick={() => setState(null)}>Hide</button>
    </div>
  );
}

function ReceiptsTable({ receipts, canVerify }) {
  return (
    <div className="overflow-x-auto">
      <p className="mb-2 text-sm text-slate-600">Receipts attached on this page:</p>
      <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
        <thead className="bg-slate-200 text-slate-700">
          <tr>
            <th className="p-2">Receipt</th>
            <th className="p-2">Purchase</th>
            <th className="p-2">File name</th>
            <th className="p-2">Type</th>
            <th className="p-2">Size</th>
            <th className="p-2">SHA-256 at upload</th>
            {canVerify && <th className="p-2">Verify</th>}
          </tr>
        </thead>
        <tbody>
          {receipts.map((r) => (
            <tr key={r.id} className="border-t border-slate-200 align-top">
              <td className="p-2">R{r.id}</td>
              <td className="p-2">#{r.purchase_id}</td>
              <td className="p-2">{r.original_filename}</td>
              <td className="p-2">{r.content_type}</td>
              <td className="p-2">{formatSize(r.size_bytes)}</td>
              <td className="break-all p-2 font-mono text-xs">{r.sha256}</td>
              {canVerify && (
                <td className="p-2">
                  <VerifyReceipt receiptId={r.id} />
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Asks the server to hash the stored file again and compare it with the hash
// stored at upload. The browser never sees or hashes the file itself.
function VerifyReceipt({ receiptId }) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function verify() {
    setError(null);
    setResult(null);
    setPending(true);
    try {
      setResult(await apiFetch(`/receipts/${receiptId}/verify`));
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <div className="space-y-2">
      <button onClick={verify} disabled={pending} aria-label={`Verify receipt #${receiptId}`} className={button}>
        {pending ? "Verifying..." : "Verify"}
      </button>
      <CodeErrorAlert error={error} />
      {result && <VerifyResult result={result} />}
    </div>
  );
}

const REASONS = {
  HASH_MISMATCH: "The stored file no longer matches the hash taken at upload.",
  FILE_MISSING: "The stored file is missing, so it could not be hashed.",
};

export function VerifyResult({ result }) {
  const ok = result.valid === true;
  return (
    <div
      role="status"
      aria-label={`Receipt #${result.receipt_id} verification`}
      className={`rounded border p-2 text-sm ${ok ? "border-green-300 bg-green-50 text-green-900" : "border-red-400 bg-red-50 text-red-900"}`}
    >
      <p className="font-bold">{ok ? "Valid" : "TAMPERED"}</p>
      {!ok && result.reason && <p>{REASONS[result.reason] ?? result.reason}</p>}
      <dl className="mt-1 font-mono text-xs">
        <dt className="font-sans font-semibold">Stored SHA-256</dt>
        <dd className="break-all">{result.stored_sha256}</dd>
        <dt className="font-sans font-semibold">Computed SHA-256</dt>
        <dd className="break-all">{result.computed_sha256 ?? "(none: file missing)"}</dd>
      </dl>
    </div>
  );
}

function VerifyByIdForm() {
  const [id, setId] = useState("");
  const [shown, setShown] = useState(null);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setShown(Number(id));
      }}
      className="max-w-xl rounded bg-white p-4 shadow"
      aria-labelledby="verify-heading"
    >
      <h3 id="verify-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Verify a receipt by ID
      </h3>
      <label htmlFor="verify-receipt-id" className={label}>
        Receipt ID
      </label>
      <div className="flex gap-2">
        <input
          id="verify-receipt-id"
          type="number"
          min={1}
          step={1}
          required
          value={id}
          onChange={(e) => {
            setId(e.target.value);
            setShown(null);
          }}
          className={`${field} max-w-xs`}
        />
        <button type="submit" className={button}>
          Look up
        </button>
      </div>
      {shown && (
        <div className="mt-3">
          <VerifyReceipt key={shown} receiptId={shown} />
        </div>
      )}
    </form>
  );
}

const emptyLine = () => ({ item_id: "", quantity: "", unit_price: "" });

// A draft purchase with 1-100 lines. unit_price is sent as the typed decimal
// string (D12); quantity as an integer. The server computes the total.
function CreatePurchaseForm({ onCreated }) {
  const [supplierId, setSupplierId] = useState("");
  const [referenceNo, setReferenceNo] = useState("");
  const [orderedOn, setOrderedOn] = useState("");
  const [lines, setLines] = useState([emptyLine()]);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  const setLine = (index, key, value) =>
    setLines((ls) => ls.map((l, i) => (i === index ? { ...l, [key]: value } : l)));

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = {
      supplier_id: Number(supplierId),
      reference_no: referenceNo.trim(),
      items: lines.map((l) => ({ item_id: Number(l.item_id), quantity: Number(l.quantity), unit_price: l.unit_price.trim() })),
    };
    if (orderedOn) body.ordered_on = orderedOn;
    try {
      const created = await apiFetch("/purchases", { method: "POST", body });
      setSupplierId("");
      setReferenceNo("");
      setOrderedOn("");
      setLines([emptyLine()]);
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-2xl rounded bg-white p-4 shadow" aria-labelledby="create-purchase-heading">
      <h2 id="create-purchase-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Create draft purchase
      </h2>
      <CodeErrorAlert error={error} className="mb-3" />

      <div className="grid grid-cols-3 gap-3">
        <div>
          <label htmlFor="purchase-supplier" className={label}>
            Supplier ID
          </label>
          <input
            id="purchase-supplier"
            type="number"
            min={1}
            step={1}
            required
            value={supplierId}
            onChange={(e) => setSupplierId(e.target.value)}
            className={field}
          />
        </div>
        <div>
          <label htmlFor="purchase-reference" className={label}>
            Reference number
          </label>
          <input
            id="purchase-reference"
            type="text"
            autoComplete="off"
            required
            maxLength={60}
            value={referenceNo}
            onChange={(e) => setReferenceNo(e.target.value)}
            className={field}
          />
        </div>
        <div>
          <label htmlFor="purchase-ordered-on" className={label}>
            Ordered on (optional)
          </label>
          <input
            id="purchase-ordered-on"
            type="date"
            value={orderedOn}
            onChange={(e) => setOrderedOn(e.target.value)}
            className={field}
          />
        </div>
      </div>

      <fieldset className="mt-4 space-y-2">
        <legend className="text-sm font-semibold text-slate-700">Lines</legend>
        {lines.map((line, i) => (
          <div key={i} className="flex items-end gap-2" role="group" aria-label={`Line ${i + 1}`}>
            <div>
              <label htmlFor={`line-item-${i}`} className={label}>
                Item ID
              </label>
              <input
                id={`line-item-${i}`}
                type="number"
                min={1}
                step={1}
                required
                value={line.item_id}
                onChange={(e) => setLine(i, "item_id", e.target.value)}
                className={field}
              />
            </div>
            <div>
              <label htmlFor={`line-qty-${i}`} className={label}>
                Quantity
              </label>
              <input
                id={`line-qty-${i}`}
                type="number"
                min={1}
                step={1}
                required
                value={line.quantity}
                onChange={(e) => setLine(i, "quantity", e.target.value)}
                className={field}
              />
            </div>
            <div>
              <label htmlFor={`line-price-${i}`} className={label}>
                Unit price (PKR)
              </label>
              <input
                id={`line-price-${i}`}
                type="text"
                inputMode="decimal"
                autoComplete="off"
                required
                maxLength={13}
                placeholder="25.00"
                value={line.unit_price}
                onChange={(e) => setLine(i, "unit_price", e.target.value)}
                className={field}
              />
            </div>
            <button
              type="button"
              onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))}
              disabled={lines.length === 1}
              aria-label={`Remove line ${i + 1}`}
              className={button}
            >
              Remove
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() => setLines((ls) => [...ls, emptyLine()])}
          disabled={lines.length >= MAX_LINES}
          className={button}
        >
          Add line
        </button>
      </fieldset>

      <button type="submit" disabled={pending} className={`${primary} mt-4`}>
        {pending ? "Creating..." : "Create draft"}
      </button>
    </form>
  );
}
