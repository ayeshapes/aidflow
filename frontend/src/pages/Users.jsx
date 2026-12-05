import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import { ROLES } from "../auth/permissions.js";
import ErrorAlert from "../components/ErrorAlert.jsx";
import Forbidden from "./Forbidden.jsx";

const PAGE_SIZE = 20; // the API allows 1-100
const DEFAULT_NEW_ROLE = "auditor"; // least privilege: read-only role

const button = "rounded border border-slate-400 px-3 py-1 disabled:opacity-40";
const field = "mt-1 w-full rounded border border-slate-300 p-2";

// User management (needs "manage_users"): list, create, change role,
// activate / deactivate. Everything goes through apiFetch; the server decides
// what is allowed, and its messages are shown as they come.
export default function Users() {
  const { user: me } = useAuth();
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0); // bump to refetch the current page
  const [list, setList] = useState({ loading: true });
  const [notice, setNotice] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [busyId, setBusyId] = useState(null);
  const [draftRoles, setDraftRoles] = useState({}); // id -> role picked but not saved yet

  useEffect(() => {
    let cancelled = false; // ignore a late answer for a page we already left
    setList({ loading: true });
    apiFetch(`/users?page=${page}&page_size=${PAGE_SIZE}`)
      .then((data) => !cancelled && setList({ data }))
      .catch((error) => !cancelled && setList({ error }));
    return () => {
      cancelled = true;
    };
  }, [page, reload]);

  // The server is the authority: if it says 403 (e.g. the role was changed
  // after this page loaded), show the same 403 page as the route guard.
  if (list.error?.status === 403) return <Forbidden />;

  // Runs one change on one user and swaps the returned row into the table.
  async function change(target, method, path, body, successMessage) {
    setBusyId(target.id);
    setActionError(null);
    setNotice(null);
    try {
      const updated = await apiFetch(path, { method, body });
      setList((l) =>
        l.data
          ? { data: { ...l.data, items: l.data.items.map((u) => (u.id === updated.id ? updated : u)) } }
          : l
      );
      setDraftRoles(({ [updated.id]: _saved, ...rest }) => rest);
      setNotice(successMessage(updated));
    } catch (error) {
      setActionError(error);
    } finally {
      setBusyId(null);
    }
  }

  const saveRole = (u) =>
    change(u, "PATCH", `/users/${u.id}/role`, { role: draftRoles[u.id] }, (x) => `${x.username} is now ${x.role}.`);
  const setActive = (u, active) =>
    change(u, "POST", `/users/${u.id}/${active ? "activate" : "deactivate"}`, undefined, (x) =>
      `${x.username} ${x.is_active ? "activated" : "deactivated"}.`
    );

  const data = list.data;
  const pageCount = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-slate-800">Users</h1>

      <CreateUserForm
        onCreated={(created) => {
          setActionError(null);
          setNotice(`User ${created.username} created.`);
          setReload((n) => n + 1); // the total changed: refetch this page
        }}
      />

      {notice && (
        <p role="status" className="max-w-3xl rounded border border-green-300 bg-green-50 p-3 text-green-900">
          {notice}
        </p>
      )}
      <ErrorAlert error={actionError} className="max-w-3xl" />

      {list.loading && <p className="text-slate-600">Loading users...</p>}
      {list.error && <ErrorAlert error={list.error} className="max-w-md" />}

      {data && (
        <div>
          <div className="overflow-x-auto">
            <table className="w-full max-w-3xl border border-slate-300 bg-white text-left text-sm">
              <thead className="bg-slate-200 text-slate-700">
                <tr>
                  <th className="p-2">ID</th>
                  <th className="p-2">Username</th>
                  <th className="p-2">Role</th>
                  <th className="p-2">Status</th>
                  <th className="p-2">Created</th>
                  <th className="p-2">Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((u) => {
                  const isMe = u.id === me.id; // the server refuses self-changes (409); do not offer them
                  const busy = busyId === u.id;
                  const draft = draftRoles[u.id] ?? u.role;
                  const why = isMe ? "You cannot change your own account" : undefined;
                  return (
                    <tr key={u.id} className="border-t border-slate-200">
                      <td className="p-2">{u.id}</td>
                      <td className="p-2">{u.username}</td>
                      <td className="p-2">{u.role}</td>
                      <td className="p-2">{u.is_active ? "Active" : "Deactivated"}</td>
                      <td className="p-2">{new Date(u.created_at).toLocaleString()}</td>
                      <td className="p-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <select
                            aria-label={`Role for ${u.username}`}
                            value={draft}
                            disabled={isMe || busy}
                            title={why}
                            onChange={(e) => setDraftRoles((d) => ({ ...d, [u.id]: e.target.value }))}
                            className="rounded border border-slate-300 p-1"
                          >
                            {ROLES.map((r) => (
                              <option key={r} value={r}>
                                {r}
                              </option>
                            ))}
                          </select>
                          <button
                            onClick={() => saveRole(u)}
                            disabled={isMe || busy || draft === u.role}
                            aria-label={`Save role for ${u.username}`}
                            className={button}
                          >
                            Save role
                          </button>
                          <button
                            onClick={() => setActive(u, !u.is_active)}
                            disabled={isMe || busy}
                            title={why}
                            aria-label={`${u.is_active ? "Deactivate" : "Activate"} ${u.username}`}
                            className={button}
                          >
                            {u.is_active ? "Deactivate" : "Activate"}
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="mt-3 flex items-center gap-3 text-sm text-slate-700">
            <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className={button}>
              Previous
            </button>
            <span>
              Page {page} of {pageCount} ({data.total} users)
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

function CreateUserForm({ onCreated }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState(DEFAULT_NEW_ROLE);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState(false);

  async function submit(event) {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      const created = await apiFetch("/users", { method: "POST", body: { username, password, role } });
      setUsername("");
      setRole(DEFAULT_NEW_ROLE);
      onCreated(created);
    } catch (err) {
      setError(err);
    } finally {
      setPassword(""); // never keep a typed password around after sending it
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} className="max-w-md rounded bg-white p-4 shadow" aria-labelledby="create-heading">
      <h2 id="create-heading" className="mb-3 text-lg font-semibold text-slate-800">
        Create user
      </h2>
      <ErrorAlert error={error} className="mb-3" />

      <label htmlFor="new-username" className="block text-sm font-medium text-slate-700">
        New username
      </label>
      <input
        id="new-username"
        type="text"
        autoComplete="off"
        required
        maxLength={50}
        value={username}
        onChange={(e) => setUsername(e.target.value)}
        className={`${field} mb-3`}
      />

      <label htmlFor="new-password" className="block text-sm font-medium text-slate-700">
        Initial password
      </label>
      <input
        id="new-password"
        type="password"
        autoComplete="new-password"
        required
        maxLength={256}
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        className={field}
      />
      <p className="mb-3 text-xs text-slate-500">At least 12 characters (the server checks the full policy).</p>

      <label htmlFor="new-role" className="block text-sm font-medium text-slate-700">
        New user's role
      </label>
      <select id="new-role" value={role} onChange={(e) => setRole(e.target.value)} className={`${field} mb-4`}>
        {ROLES.map((r) => (
          <option key={r} value={r}>
            {r}
          </option>
        ))}
      </select>

      <button type="submit" disabled={pending} className="rounded bg-slate-800 px-4 py-2 text-white disabled:opacity-50">
        {pending ? "Creating..." : "Create user"}
      </button>
    </form>
  );
}
