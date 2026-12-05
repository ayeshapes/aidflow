import { useEffect, useState } from "react";
import { apiFetch } from "../api/client.js";
import ErrorAlert from "../components/ErrorAlert.jsx";

// Calls GET /api/health once and shows what came back.
export default function Health() {
  const [state, setState] = useState({ loading: true });

  useEffect(() => {
    let cancelled = false; // ignore the answer if the page was closed meanwhile
    apiFetch("/health")
      .then((data) => !cancelled && setState({ data }))
      .catch((error) => !cancelled && setState({ error }));
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.loading) {
    return <p className="text-slate-600">Checking the backend...</p>;
  }

  if (state.error) return <ErrorAlert error={state.error} className="max-w-md" />;

  return (
    <div className="max-w-md rounded border border-green-300 bg-green-50 p-4 text-green-900">
      <p className="font-semibold">Backend is healthy</p>
      <p>status: {state.data.status}</p>
      <p>database: {state.data.db ? "connected" : "not connected"}</p>
    </div>
  );
}
