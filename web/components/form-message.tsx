/** Inline form feedback. Errors are assertive alerts; notices are polite status. */

export function FormError({ message }: { message: string | null | undefined }) {
  if (!message) {
    return null;
  }
  return (
    <p className="form-message form-message-error" role="alert">
      {message}
    </p>
  );
}

export function FormNotice({
  message,
  tone = "ok",
}: {
  message: string | null | undefined;
  tone?: "ok" | "warn";
}) {
  if (!message) {
    return null;
  }
  return (
    <p
      className={`form-message ${tone === "warn" ? "form-message-warn" : "form-message-ok"}`}
      role="status"
    >
      {message}
    </p>
  );
}
