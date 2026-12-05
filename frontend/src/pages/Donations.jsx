import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { hasCapability } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100
const DONOR_TYPES = ["individual", "organization"];
const DONATION_TYPES = [
  { value: "cash", label: "Cash" },
  { value: "in_kind", label: "In kind" },
];

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const primary = "rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50";
const field = "mt-1 w-full rounded border border-slate-300 p-2";
const label = "block text-sm font-medium text-slate-700";

// Money arrives as a decimal string ("1250.5" or "1250.50", D12). Show it with
// exactly two decimals without converting to a float, so nothing is rounded.
export function formatAmount(amount) {
  if (amount == null) return "";
  const m = /^(-?\d+)(?:\.(\d{0,2}))?$/.exec(String(amount));
  return m ? `${m[1]}.${(m[2] ?? "").padEnd(2, "0")}` : String(amount);
}

const today = () => new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD in local time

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

// Donors and donations (needs "view_donations"). Creating donors and donations
// and cancelling a donation need "edit_donations"; the controls are hidden for
// other roles, but the server decides, and its messages are shown as they come.
// Donor contact data is shown exactly as the server returns it and is not kept
// anywhere except this component's state.
export default function Donations() {
  const { user } = useAuth();
  const canEdit = hasCapability(user, "edit_donations");

  const [donorPage, setDonorPage] = useState(1);
  const [donorReload, setDonorReload] = useState(0);
  const [donors] = usePagedList("/donors", donorPage, donorReload);

  const [donationPage, setDonationPage] = useState(1);
  const [donationReload, setDonationReload] = useState(0);
  const [donations, setDonations] = usePagedList("/donations", donationPage, donationReload);

  const [notice, setNotice] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [confirmId, setConfirmId] = useState(null); // donation whose cancel is being confirmed
  const [reason, setReason] = useState("");
  const [busyId, setBusyId] = useState(null);

  // The server is the authority: a 403 on either list shows the 403 page.
  if (donors.error?.status === 403 || donations.error?.status === 403) return <Forbidden />;

  function announce(message) {
    setActionError(null);
    setNotice(message);
  }

  function askCancel(id) {
    setConfirmId(id);
    setReason("");
    setActionError(null);
    setNotice(null);
  }

  async function confirmCancel(donation) {
    setBusyId(donation.id);
    setActionError(null);
    setNotice(null);
    try {
      const updated = await apiFetch(`/donations/${donation.id}/cancel`, { method: "POST", body: { reason } });
      setDonations((l) =>
        l.data
          ? { data: { ...l.data, items: l.data.items.map((d) => (d.id === updated.id ? updated : d)) } }
          : l
      );
      setConfirmId(null);
      setReason("");
      setNotice(`Donation #${updated.id} cancelled.`);
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold text-slate-800">Donations</h1>

      {notice && (
        <p role="status" className="max-w-4xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}
      <ErrorAlert error={actionError} className="max-w-4xl" />

      <section aria-labelledby="donations-heading" className="space-y-4">
        <h2 id="donations-heading" className="text-xl font-semibold text-slate-800">
          Donations
        </h2>

        {canEdit && (
          <CreateDonationForm
            onCreated={(created) => {
              const what = created.amount != null ? `${formatAmount(created.amount)} ${created.currency}` : "in kind";
              announce(`Donation #${created.id} recorded (${what}).`);
              setDonationReload((n) => n + 1);
            }}
          />
        )}

        {donations.loading && <p className="text-slate-600">Loading donations...</p>}
        {donations.error && <ErrorAlert error={donations.error} className="max-w-md" />}
        {donations.data && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full max-w-5xl border border-slate-300 bg-white text-left text-sm">
                <thead className="bg-slate-200 text-slate-700">
                  <tr>
                    <th className="p-2">ID</th>
                    <th className="p-2">Donor ID</th>
                    <th className="p-2">Type</th>
                    <th className="p-2">Amount</th>
                    <th className="p-2">Description</th>
                    <th className="p-2">Received on</th>
                    <th className="p-2">Status</th>
                    {canEdit && <th className="p-2">Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {donations.data.items.map((d) => (
                    <tr key={d.id} className="border-t border-slate-200 align-top">
                      <td className="p-2">#{d.id}</td>
                      <td className="p-2">{d.donor_id}</td>
                      <td className="p-2">{d.donation_type === "in_kind" ? "In kind" : "Cash"}</td>
                      <td className="p-2 text-right">{d.amount != null ? `${formatAmount(d.amount)} ${d.currency}` : "-"}</td>
                      <td className="p-2">{d.description ?? "-"}</td>
                      <td className="p-2">{d.received_on}</td>
                      <td className="p-2">
                        {d.status}
                        {d.void_reason ? ` (reason: ${d.void_reason})` : ""}
                      </td>
                      {canEdit && (
                        <td className="p-2">
                          {d.status === "recorded" && confirmId !== d.id && (
                            <button onClick={() => askCancel(d.id)} aria-label={`Cancel donation #${d.id}`} className={button}>
                              Cancel
                            </button>
                          )}
                          {d.status === "recorded" && confirmId === d.id && (
                            <fieldset
                              aria-label={`Confirm cancelling donation #${d.id}`}
                              className="space-y-2 rounded border border-amber-300 bg-amber-50 p-2"
                            >
                              <p className="text-amber-900">Cancel donation #{d.id}? It will be marked void.</p>
                              <label htmlFor={`cancel-reason-${d.id}`} className={label}>
                                Reason
                              </label>
                              <input
                                id={`cancel-reason-${d.id}`}
                                type="text"
                                maxLength={255}
                                value={reason}
                                onChange={(e) => setReason(e.target.value)}
                                className="w-full rounded border border-slate-300 p-1"
                              />
                              <div className="flex gap-2">
                                <button
                                  onClick={() => confirmCancel(d)}
                                  disabled={!reason.trim() || busyId === d.id}
                                  className={button}
                                >
                                  Confirm cancel
                                </button>
                                <button onClick={() => setConfirmId(null)} disabled={busyId === d.id} className={button}>
                                  Keep donation
                                </button>
                              </div>
                            </fieldset>
                          )}
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={donationPage} total={donations.data.total} noun="donations" onPage={setDonationPage} />
          </div>
        )}
      </section>

      <section aria-labelledby="donors-heading" className="space-y-4">
        <h2 id="donors-heading" className="text-xl font-semibold text-slate-800">
          Donors
        </h2>

        {canEdit && (
          <CreateDonorForm
            onCreated={(created) => {
              announce(`Donor ${created.display_name} created.`);
              setDonorReload((n) => n + 1);
            }}
          />
        )}

        {donors.loading && <p className="text-slate-600">Loading donors...</p>}
        {donors.error && <ErrorAlert error={donors.error} className="max-w-md" />}
        {donors.data && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full max-w-5xl border border-slate-300 bg-white text-left text-sm">
                <thead className="bg-slate-200 text-slate-700">
                  <tr>
                    <th className="p-2">ID</th>
                    <th className="p-2">Name</th>
                    <th className="p-2">Type</th>
                    <th className="p-2">Email</th>
                    <th className="p-2">Phone</th>
                    <th className="p-2">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {donors.data.items.map((d) => (
                    <tr key={d.id} className="border-t border-slate-200">
                      <td className="p-2">{d.id}</td>
                      <td className="p-2">{d.display_name}</td>
                      <td className="p-2">{d.donor_type}</td>
                      <td className="p-2">{d.email ?? "-"}</td>
                      <td className="p-2">{d.phone ?? "-"}</td>
                      <td className="p-2">{d.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={donorPage} total={donors.data.total} noun="donors" onPage={setDonorPage} />
          </div>
        )}
      </section>
    </div>
  );
}

// Sends only the fields that were filled in; the server validates everything.
function CreateDonorForm({ onCreated }) {
  const [donorType, setDonorType] = useState(DONOR_TYPES[0]);
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = { donor_type: donorType, display_name: displayName };
    if (email.trim()) body.email = email.trim();
    if (phone.trim()) body.phone = phone.trim();
    try {
      const created = await apiFetch("/donors", { method: "POST", body });
      setDonorType(DONOR_TYPES[0]);
      setDisplayName("");
      setEmail("");
      setPhone("");
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-md rounded bg-white p-4 shadow" aria-labelledby="create-donor-heading">
      <h3 id="create-donor-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Create donor
      </h3>
      <ErrorAlert error={error} className="mb-3" />

      <label htmlFor="donor-type" className={label}>
        Donor type
      </label>
      <select id="donor-type" value={donorType} onChange={(e) => setDonorType(e.target.value)} className={`${field} mb-3`}>
        {DONOR_TYPES.map((t) => (
          <option key={t} value={t}>
            {t}
          </option>
        ))}
      </select>

      <label htmlFor="donor-name" className={label}>
        Display name
      </label>
      <input
        id="donor-name"
        type="text"
        autoComplete="off"
        required
        maxLength={120}
        value={displayName}
        onChange={(e) => setDisplayName(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="donor-email" className={label}>
        Email (optional)
      </label>
      <input
        id="donor-email"
        type="text"
        autoComplete="off"
        maxLength={254}
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="donor-phone" className={label}>
        Phone (optional)
      </label>
      <input
        id="donor-phone"
        type="text"
        autoComplete="off"
        maxLength={30}
        value={phone}
        onChange={(e) => setPhone(e.target.value)}
        className={`${field} mb-4`}
      />

      <button type="submit" disabled={pending} className={primary}>
        {pending ? "Creating..." : "Create donor"}
      </button>
    </form>
  );
}

// Cash needs an amount (sent as the typed decimal string, never a float, D12);
// in-kind needs a description and sends no amount.
function CreateDonationForm({ onCreated }) {
  const [donorId, setDonorId] = useState("");
  const [donationType, setDonationType] = useState("cash");
  const [amount, setAmount] = useState("");
  const [description, setDescription] = useState("");
  const [receivedOn, setReceivedOn] = useState(today);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);
  const isCash = donationType === "cash";

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    const body = { donor_id: Number(donorId), donation_type: donationType, received_on: receivedOn };
    if (isCash) body.amount = amount.trim();
    if (description.trim()) body.description = description.trim();
    try {
      const created = await apiFetch("/donations", { method: "POST", body });
      setDonorId("");
      setAmount("");
      setDescription("");
      setReceivedOn(today());
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-md rounded bg-white p-4 shadow" aria-labelledby="create-donation-heading">
      <h3 id="create-donation-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Record donation
      </h3>
      <ErrorAlert error={error} className="mb-3" />

      <label htmlFor="donation-donor" className={label}>
        Donor ID
      </label>
      <input
        id="donation-donor"
        type="number"
        min={1}
        step={1}
        required
        value={donorId}
        onChange={(e) => setDonorId(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="donation-type" className={label}>
        Donation type
      </label>
      <select
        id="donation-type"
        value={donationType}
        onChange={(e) => setDonationType(e.target.value)}
        className={`${field} mb-3`}
      >
        {DONATION_TYPES.map((t) => (
          <option key={t.value} value={t.value}>
            {t.label}
          </option>
        ))}
      </select>

      {isCash && (
        <>
          <label htmlFor="donation-amount" className={label}>
            Amount (PKR)
          </label>
          <input
            id="donation-amount"
            type="text"
            inputMode="decimal"
            autoComplete="off"
            required
            maxLength={13}
            placeholder="1250.00"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            className={`${field} mb-3`}
          />
        </>
      )}

      <label htmlFor="donation-description" className={label}>
        {isCash ? "Description (optional)" : "Description"}
      </label>
      <input
        id="donation-description"
        type="text"
        autoComplete="off"
        required={!isCash}
        maxLength={500}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="donation-received" className={label}>
        Received on
      </label>
      <input
        id="donation-received"
        type="date"
        required
        value={receivedOn}
        onChange={(e) => setReceivedOn(e.target.value)}
        className={`${field} mb-4`}
      />

      <button type="submit" disabled={pending} className={primary}>
        {pending ? "Recording..." : "Record donation"}
      </button>
    </form>
  );
}
