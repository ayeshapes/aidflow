import { describeError } from "../api/errors.js";

// One place that renders an ApiError, so every page shows the backend's
// message plus the status-specific wording from api/errors.js.
export default function ErrorAlert({ error, className = "" }) {
  if (!error) return null;
  const { title, message, hint, code, status } = describeError(error);
  return (
    <div role="alert" className={`rounded border border-red-300 bg-red-50 p-3 text-red-800 ${className}`}>
      <p className="font-semibold">{title}</p>
      <p>{message}</p>
      {hint && <p className="text-sm">{hint}</p>}
      <p className="text-sm">
        code: {code}
        {status ? ` (HTTP ${status})` : ""}
      </p>
    </div>
  );
}
