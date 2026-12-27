// HTMX leaves the current panel and form values intact on failed requests.
document.addEventListener("htmx:afterRequest", ({ detail }) => {
  const panel = detail.elt.closest(".lb-history");
  if (!panel) return;
  const alert = panel.querySelector("[role=alert]");
  alert.hidden = detail.successful;
  if (detail.successful) return;
  let message = "Request failed. Check access and try again.";
  if (detail.xhr.getResponseHeader("Content-Type")?.includes("application/json")) {
    const { detail: reason } = JSON.parse(detail.xhr.responseText);
    message = typeof reason === "string" ? reason : "Check the form values.";
  }
  alert.textContent = message;
});
