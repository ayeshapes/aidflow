import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

// Suppliers (needs "view_purchases"). Creating a supplier needs
// "manage_procurement"; the form is hidden for other roles, but the server
// decides, and its messages are shown as they come.
export default function Suppliers() {
  const { user } = useAuth();
  const canManage = hasCapability(user, "manage_procurement");
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0); // bump to refetch the current page
  const [list, setList] = useState({ loading: true });
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    let cancelled = false; // ignore a late answer for a page we already left
    setList({ loading: true });
    apiFetch(`/suppliers?page=${page}&page_size=${PAGE_SIZE}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, reload]);

  // The server is the authority: a 403 shows the same page as the route guard.
  if (list.error?.status === 403) return <Forbidden />;

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-slate-800">Suppliers</h1>

      {canManage && (
        <CreateSupplierForm
          onCreated={(created) => {
            setNotice(`Supplier ${created.name} created.`);
            setReload((n) => n + 1); // the total changed: refetch this page
          }}
        />
      )}

      {notice && (
        <p role="status" className="max-w-3xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}

      {list.loading && <p className="text-slate-600">Loading suppliers...</p>}
      {list.error && <ErrorAlert error={list.error} className="max-w-md" />}

      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-4xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  <th className="p-2">ID</th>
                  <th className="p-2">Name</th>
                  <th className="p-2">Contact</th>
                  <th className="p-2">Phone</th>
                  <th className="p-2">Address</th>
                  <th className="p-2">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((s) => (
                  <tr key={s.id} className="border-t border-slate-200">
                    <td className="p-2">{s.id}</td>
                    <td className="p-2">{s.name}</td>
                    <td className="p-2">{s.contact_name ?? "-"}</td>
                    <td className="p-2">{s.contact_phone ?? "-"}</td>
                    <td className="p-2">{s.address ?? "-"}</td>
                    <td className="p-2">{s.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>
              Previous
            </button>
            <span>
              Page {page} of {pageCount} ({data.total} suppliers)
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

// Sends only the fields that were filled in; the server validates everything.
function CreateSupplierForm({ onCreated }) {
  const [name, setName] = useState("");
  const [contactName, setContactName] = useState("");
  const [contactPhone, setContactPhone] = useState("");
  const [address, setAddress] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = { name };
    if (contactName.trim()) body.contact_name = contactName.trim();
    if (contactPhone.trim()) body.contact_phone = contactPhone.trim();
    if (address.trim()) body.address = address.trim();
    try {
      const created = await apiFetch("/suppliers", { method: "POST", body });
      setName("");
      setContactName("");
      setContactPhone("");
      setAddress("");
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  const input = (id, text, value, setValue, maxLength, extra = {}) => (
    <>
      <label htmlFor={id} className={label}>
        {text}
      </label>
      <input
        id={id}
        type="text"
        autoComplete="off"
        maxLength={maxLength}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        className={`${field} mb-3`}
        {...extra}
      />
    </>
  );

  return (
    <form onSubmit={submit} className="max-w-md rounded bg-white p-4 shadow" aria-labelledby="create-supplier-heading">
      <h2 id="create-supplier-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Create supplier
      </h2>
      <ErrorAlert error={error} className="mb-3" />
      {input("supplier-name", "Supplier name", name, setName, 120, { required: true })}
      {input("supplier-contact", "Contact name (optional)", contactName, setContactName, 120)}
      {input("supplier-phone", "Contact phone (optional)", contactPhone, setContactPhone, 30)}
      {input("supplier-address", "Address (optional)", address, setAddress, 255)}
      <button type="submit" disabled={pending} className="mt-1 rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        {pending ? "Creating..." : "Create supplier"}
      </button>
    </form>
  );
}
