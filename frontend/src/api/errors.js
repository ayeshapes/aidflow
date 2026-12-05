// Turns an ApiError into what the UI shows. The backend's own message
// ({"error": {"code", "message"}}) is always kept; this only adds a title and,
// where it helps, a hint that is specific to the status code.
const TITLES = {
  401: "Authentication failed",
  403: "Not allowed",
  409: "Conflict",
  422: "Check your input",
  429: "Too many requests",
};

function waitHint(seconds) {
  if (seconds == null) return "Please wait a moment and try again.";
  return `Try again in ${seconds} ${seconds === 1 ? "second" : "seconds"}.`;
}

export function describeError(error) {
  const status = error?.status ?? 0;
  const message = error?.message || "Something went wrong.";
  let title = TITLES[status];
  let hint = null;

  if (status === 0) title = "Cannot reach the server";
  else if (status >= 500) title = "Server error";
  title ??= "Request failed";

  if (status === 403) hint = "Your role does not allow this action.";
  if (status === 429) hint = waitHint(error.retryAfter ?? null);

  return { title, message, hint, code: error?.code ?? "UNKNOWN_ERROR", status };
}
