import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { beneficiaryPiiLevel, hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

const PII_NOTE = {
  full: "You see full personal details for the beneficiaries assigned to you.",
  masked: "Personal details are masked for your role (last 4 characters shown).",
  none: "Personal details are hidden for your role.",
};

// Beneficiaries (needs "view_beneficiary"). The server scopes the list (a
// field officer gets only their own people) and redacts personal details by
// role; this page shows what it gets. Registering needs
// "register_beneficiary", assigning needs "assign_beneficiary".
export default function Beneficiaries() {
  const { user } = useAuth();
  const canRegister = hasCapability(user, "register_beneficiary");
  const canAssign = hasCapability(user, "assign_beneficiary");
  const piiLevel = beneficiaryPiiLevel(user);
  const [page, setPage] = useState(1);
  const [filters, setFilters] = useState({ region: "", status: "" });
  const [reload, setReload] = useState(0);
  const [list, setList] = useState({ loading: true });
  const [notice, setNotice] = useState(null);

  useEffect(() => {
    let cancelled = false;
    setList({ loading: true });
    const query = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (filters.region) query.set("region", filters.region);
    if (filters.status) query.set("status", filters.status);
    apiFetch(`/beneficiaries?${query}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, filters, reload]);

  if (list.error?.status === 403) return <Forbidden />;

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const pii = (value) => value ?? (piiLevel === "none" ? "hidden" : "-");
  const done = (message) => {
    setNotice(message);
    setReload((n) => n + 1);
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-slate-800">Beneficiaries</h1>
      <p className="text-sm text-slate-600">{PII_NOTE[piiLevel]}</p>

      {(canRegister || canAssign) && (
        <div className="flex flex-wrap gap-6">
          {canRegister && (
            <RegisterForm
              canChooseOfficer={canAssign}
              onCreated={(created) => done(`Beneficiary #${created.id} registered.`)}
            />
          )}
          {canAssign && (
            <AssignForm onAssigned={(b) => done(`Beneficiary #${b.id} assigned to officer #${b.assigned_officer_id}.`)} />
          )}
        </div>
      )}

      {notice && (
        <p role="status" className="max-w-3xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}

      <Filters
        value={filters}
        onChange={(next) => {
          setFilters(next);
          setPage(1);
        }}
      />

      {list.loading && <p className="text-slate-600">Loading beneficiaries...</p>}
      {list.error && <ErrorAlert error={list.error} className="max-w-md" />}

      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-6xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  <th className="p-2">ID</th>
                  <th className="p-2">Name</th>
                  <th className="p-2">National ID</th>
                  <th className="p-2">Phone</th>
                  <th className="p-2">Address</th>
                  <th className="p-2">Household</th>
                  <th className="p-2">Region</th>
                  <th className="p-2">Status</th>
                  <th className="p-2">Officer</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((b) => (
                  <tr key={b.id} className="border-t border-slate-200">
                    <td className="p-2">{b.id}</td>
                    <td className="p-2">{pii(b.full_name)}</td>
                    <td className="p-2">{pii(b.national_id)}</td>
                    <td className="p-2">{pii(b.phone)}</td>
                    <td className="p-2">{pii(b.address)}</td>
                    <td className="p-2">{b.household_size}</td>
                    <td className="p-2">{b.region}</td>
                    <td className="p-2">{b.status}</td>
                    <td className="p-2">{b.assigned_officer_id ?? "unassigned"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data.items.length === 0 && <p className="mt-2 text-slate-600">No beneficiaries to show.</p>}
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>
              Previous
            </button>
            <span>
              Page {page} of {pageCount} ({data.total} beneficiaries)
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

function Filters({ value, onChange }) {
  const [region, setRegion] = useState(value.region);
  const [status, setStatus] = useState(value.status);
  return (
    <form
      className="flex max-w-3xl flex-wrap items-end gap-3"
      aria-label="Filter beneficiaries"
      onSubmit={(e) => {
        e.preventDefault();
        onChange({ region: region.trim(), status });
      }}
    >
      <div>
        <label htmlFor="filter-region" className={label}>
          Filter by region
        </label>
        <input id="filter-region" type="text" maxLength={60} value={region}
          onChange={(e) => setRegion(e.target.value)} className={field} />
      </div>
      <div>
        <label htmlFor="filter-status" className={label}>
          Filter by status
        </label>
        <select id="filter-status" value={status} onChange={(e) => setStatus(e.target.value)} className={field}>
          <option value="">Any</option>
          <option value="active">active</option>
          <option value="inactive">inactive</option>
        </select>
      </div>
      <button type="submit" className={button}>
        Apply filters
      </button>
    </form>
  );
}

// Sends only the fields that were filled in; the server validates everything
// and encrypts the personal details before storing them. A field officer's
// beneficiaries are always assigned to themselves by the server.
function RegisterForm({ canChooseOfficer, onCreated }) {
  const empty = { fullName: "", nationalId: "", phone: "", address: "", householdSize: "1", region: "", officerId: "" };
  const [form, setForm] = useState(empty);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = { full_name: form.fullName, household_size: Number(form.householdSize), region: form.region };
    if (form.nationalId.trim()) body.national_id = form.nationalId.trim();
    if (form.phone.trim()) body.phone = form.phone.trim();
    if (form.address.trim()) body.address = form.address.trim();
    if (canChooseOfficer && form.officerId.trim()) body.assigned_officer_id = Number(form.officerId);
    try {
      const created = await apiFetch("/beneficiaries", { method: "POST", body });
      setForm(empty);
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  const input = (id, text, key, maxLength, extra = {}) => (
    <>
      <label htmlFor={id} className={label}>
        {text}
      </label>
      <input id={id} type="text" autoComplete="off" maxLength={maxLength} value={form[key]}
        onChange={set(key)} className={`${field} mb-3`} {...extra} />
    </>
  );

  return (
    <form onSubmit={submit} className="w-full max-w-md rounded bg-white p-4 shadow" aria-labelledby="register-heading">
      <h2 id="register-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Register beneficiary
      </h2>
      <ErrorAlert error={error} className="mb-3" />
      {input("ben-name", "Full name", "fullName", 120, { required: true })}
      {input("ben-nid", "National ID (optional)", "nationalId", 20)}
      {input("ben-phone", "Phone (optional)", "phone", 30)}
      {input("ben-address", "Address (optional)", "address", 255)}
      {input("ben-household", "Household size", "householdSize", 2, { type: "number", min: 1, max: 50, required: true })}
      {input("ben-region", "Region", "region", 60, { required: true })}
      {canChooseOfficer && input("ben-officer", "Assigned field officer ID (optional)", "officerId", 10, { type: "number", min: 1 })}
      <button type="submit" disabled={pending} className="mt-1 rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        {pending ? "Registering..." : "Register beneficiary"}
      </button>
    </form>
  );
}

function AssignForm({ onAssigned }) {
  const [beneficiaryId, setBeneficiaryId] = useState("");
  const [officerId, setOfficerId] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      const updated = await apiFetch(`/beneficiaries/${Number(beneficiaryId)}/assign`, {
        method: "POST",
        body: { officer_id: Number(officerId) },
      });
      setBeneficiaryId("");
      setOfficerId("");
      onAssigned(updated);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="w-full max-w-xs self-start rounded bg-white p-4 shadow" aria-labelledby="assign-heading">
      <h2 id="assign-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Assign to officer
      </h2>
      <ErrorAlert error={error} className="mb-3" />
      <label htmlFor="assign-ben" className={label}>
        Beneficiary ID
      </label>
      <input id="assign-ben" type="number" min={1} required value={beneficiaryId}
        onChange={(e) => setBeneficiaryId(e.target.value)} className={`${field} mb-3`} />
      <label htmlFor="assign-officer" className={label}>
        Field officer ID
      </label>
      <input id="assign-officer" type="number" min={1} required value={officerId}
        onChange={(e) => setOfficerId(e.target.value)} className={`${field} mb-3`} />
      <button type="submit" disabled={pending} className="mt-1 rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        {pending ? "Assigning..." : "Assign"}
      </button>
    </form>
  );
}
