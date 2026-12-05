import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";
import { CodeErrorAlert } from "./Purchases.jsx";

const PAGE_SIZE = 20; // the API allows 1-100
const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const primary = "rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

const REASON_LABELS = {
  purchase_receipt: "Purchase received",
  donation_receipt: "Donation received",
  distribution: "Distribution",
  distribution_correction: "Distribution correction",
  adjustment_count: "Adjustment (count)",
  adjustment_damage: "Adjustment (damage)",
};

// "2026-11-15T10:20:30Z" -> "2026-11-15 10:20 UTC", without time-zone conversion.
const formatTime = (iso) => (iso ? `${String(iso).replace("T", " ").slice(0, 16)} UTC` : "-");

function usePagedList(path, page, reload) {
  const [list, setList] = useState({ loading: true });
  useEffect(() => {
    let cancelled = false;
    setList({ loading: true });
    apiFetch(`${path}?page=${page}&page_size=${PAGE_SIZE}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [path, page, reload]);
  return list;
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

// Stock and movement history (needs "view_inventory", every role). Only roles
// with "record_stock_movements" (warehouse) see the adjustment form; the
// server decides. quantity_on_hand changes only through movements (D1).
export default function Inventory() {
  const { user } = useAuth();
  const canAdjust = hasCapability(user, "record_stock_movements");

  const [itemPage, setItemPage] = useState(1);
  const [movementPage, setMovementPage] = useState(1);
  const [reload, setReload] = useState(0);
  const items = usePagedList("/items", itemPage, reload);
  const movements = usePagedList("/inventory/movements", movementPage, reload);
  const [notice, setNotice] = useState(null);

  if (items.error?.status === 403 || movements.error?.status === 403) return <Forbidden />;

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold text-slate-800">Inventory</h1>

      {notice && (
        <p role="status" className="max-w-4xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}

      {canAdjust && (
        <AdjustmentForm
          onStart={() => setNotice(null)}
          onCreated={(m) => {
            setNotice(
              `Adjustment #${m.id} recorded: ${m.movement_type} ${m.quantity} for item ${m.item_id}.`
            );
            setReload((n) => n + 1);
          }}
        />
      )}

      <section aria-labelledby="stock-heading" className="space-y-4">
        <h2 id="stock-heading" className="text-xl font-semibold text-slate-800">
          Stock
        </h2>
        {items.loading && <p className="text-slate-600">Loading stock...</p>}
        {items.error && <ErrorAlert error={items.error} className="max-w-md" />}
        {items.data && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full max-w-5xl border border-slate-300 bg-white text-left text-sm">
                <thead className="bg-slate-200 text-slate-700">
                  <tr>
                    <th className="p-2">ID</th>
                    <th className="p-2">SKU</th>
                    <th className="p-2">Name</th>
                    <th className="p-2">Unit</th>
                    <th className="p-2">On hand</th>
                    <th className="p-2">Reorder level</th>
                    <th className="p-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {items.data.items.map((i) => {
                    const low = i.quantity_on_hand <= i.reorder_level;
                    return (
                      <tr key={i.id} className={`border-t border-slate-200 ${low ? "bg-amber-50" : ""}`}>
                        <td className="p-2">{i.id}</td>
                        <td className="p-2">{i.sku}</td>
                        <td className="p-2">{i.name}</td>
                        <td className="p-2">{i.unit}</td>
                        <td className="p-2 text-right">
                          {i.quantity_on_hand}
                          {low && <span className="ml-2 text-xs font-semibold text-amber-800">(low)</span>}
                        </td>
                        <td className="p-2 text-right">{i.reorder_level}</td>
                        <td className="p-2">{i.status}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <Pager page={itemPage} total={items.data.total} noun="items" onPage={setItemPage} />
          </div>
        )}
      </section>

      <section aria-labelledby="movements-heading" className="space-y-4">
        <h2 id="movements-heading" className="text-xl font-semibold text-slate-800">
          Movement history
        </h2>
        {movements.loading && <p className="text-slate-600">Loading movements...</p>}
        {movements.error && <ErrorAlert error={movements.error} className="max-w-md" />}
        {movements.data && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
                <thead className="bg-slate-200 text-slate-700">
                  <tr>
                    <th className="p-2">ID</th>
                    <th className="p-2">When</th>
                    <th className="p-2">Item ID</th>
                    <th className="p-2">Type</th>
                    <th className="p-2">Quantity</th>
                    <th className="p-2">Reason</th>
                    <th className="p-2">Reference</th>
                    <th className="p-2">Note</th>
                    <th className="p-2">User ID</th>
                  </tr>
                </thead>
                <tbody>
                  {movements.data.items.map((m) => (
                    <tr key={m.id} className="border-t border-slate-200">
                      <td className="p-2">M{m.id}</td>
                      <td className="p-2">{formatTime(m.created_at)}</td>
                      <td className="p-2">{m.item_id}</td>
                      <td className="p-2">{m.movement_type}</td>
                      <td className="p-2 text-right">{m.quantity}</td>
                      <td className="p-2">{REASON_LABELS[m.reason] ?? m.reason}</td>
                      <td className="p-2">{m.reference_id ?? "-"}</td>
                      <td className="p-2">{m.note ?? "-"}</td>
                      <td className="p-2">{m.user_id}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={movementPage} total={movements.data.total} noun="movements" onPage={setMovementPage} />
          </div>
        )}
      </section>
    </div>
  );
}

// POST /inventory/adjustments: {item_id, direction, quantity, note}. The note
// is the written reason and is required (1-255); the server re-checks it.
function AdjustmentForm({ onStart, onCreated }) {
  const [itemId, setItemId] = useState("");
  const [direction, setDirection] = useState("in");
  const [quantity, setQuantity] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    onStart();
    if (!note.trim()) {
      setError({ status: 0, code: "REASON_REQUIRED", message: "Write the reason for this adjustment." });
      return;
    }
    setError(null);
    setPending(true);
    try {
      const created = await apiFetch("/inventory/adjustments", {
        method: "POST",
        body: { item_id: Number(itemId), direction, quantity: Number(quantity), note: note.trim() },
      });
      setItemId("");
      setDirection("in");
      setQuantity("");
      setNote("");
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-md rounded bg-white p-4 shadow" aria-labelledby="adjust-heading">
      <h2 id="adjust-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Stock adjustment
      </h2>
      <CodeErrorAlert error={error} className="mb-3" />

      <label htmlFor="adjust-item" className={label}>
        Item ID
      </label>
      <input
        id="adjust-item"
        type="number"
        min={1}
        step={1}
        required
        value={itemId}
        onChange={(e) => setItemId(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="adjust-direction" className={label}>
        Direction
      </label>
      <select
        id="adjust-direction"
        value={direction}
        onChange={(e) => setDirection(e.target.value)}
        className={`${field} mb-3`}
      >
        <option value="in">In (add stock)</option>
        <option value="out">Out (remove stock)</option>
      </select>

      <label htmlFor="adjust-quantity" className={label}>
        Quantity
      </label>
      <input
        id="adjust-quantity"
        type="number"
        min={1}
        step={1}
        required
        value={quantity}
        onChange={(e) => setQuantity(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="adjust-note" className={label}>
        Reason (required)
      </label>
      <input
        id="adjust-note"
        type="text"
        autoComplete="off"
        maxLength={255}
        value={note}
        onChange={(e) => setNote(e.target.value)}
        className={`${field} mb-4`}
      />

      <button type="submit" disabled={pending} className={primary}>
        {pending ? "Recording..." : "Record adjustment"}
      </button>
    </form>
  );
}
