document.addEventListener("DOMContentLoaded", () => {
  let dialogTrigger = null;
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    const status = event.detail.xhr?.status || 0;
    if (status >= 400 && status < 500) {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
    }
  });

  const formatTimes = (root = document) => root.querySelectorAll("time[data-iso]").forEach((node) => {
    const date = new Date(node.dataset.iso);
    if (!Number.isNaN(date.getTime())) {
      node.textContent = new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
    }
  });
  formatTimes();

  document.body.addEventListener("htmx:afterSwap", () => formatTimes());
  document.addEventListener("click", (event) => {
    const close = event.target.closest(".notification-close");
    if (close) close.closest(".notification")?.remove();

    const copy = event.target.closest("[data-copy]");
    if (copy) {
      navigator.clipboard?.writeText(copy.dataset.copy);
      copy.textContent = "Copied";
      setTimeout(() => { copy.textContent = "Copy"; }, 1200);
    }

    const deleteButton = event.target.closest("[data-confirm-delete]");
    if (deleteButton) {
      event.preventDefault();
      event.stopPropagation();
      const dialog = document.querySelector("#confirm-dialog");
      dialogTrigger = deleteButton;
      dialog.hidden = false;
      dialog.dataset.sourceUrl = deleteButton.getAttribute("hx-post");
      dialog.dataset.values = deleteButton.getAttribute("hx-vals") || "{}";
      dialog.querySelector("[data-dialog-confirm]").focus();
    }
  }, true);

  const dialog = document.querySelector("#confirm-dialog");
  dialog?.querySelector("[data-dialog-cancel]").addEventListener("click", () => {
    dialog.hidden = true;
    dialogTrigger?.focus();
    dialogTrigger = null;
  });
  dialog?.querySelector("[data-dialog-confirm]").addEventListener("click", () => {
    let values = {};
    try { values = JSON.parse(dialog.dataset.values); } catch (_) {}
    htmx.ajax("POST", dialog.dataset.sourceUrl, {
      target: "#operation-response",
      swap: "none",
      values,
    });
    dialog.hidden = true;
    dialogTrigger?.focus();
    dialogTrigger = null;
  });
  dialog?.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.hidden = true;
      dialogTrigger?.focus();
      dialogTrigger = null;
      return;
    }
    if (event.key === "Tab") {
      const buttons = [...dialog.querySelectorAll("button:not([disabled])")];
      const first = buttons[0];
      const last = buttons[buttons.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
});
