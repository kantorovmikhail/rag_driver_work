document.addEventListener("DOMContentLoaded", () => {
  const datasetForm = document.querySelector("[data-dataset-form]");
  const datasetSelect = document.getElementById("test_id");
  const questionTransfer = document.querySelector("[data-question-transfer]");
  const questionInput = document.getElementById("query");
  const sourceSelect = document.getElementById("source_selection");
  const askButton = document.querySelector(".ask-button");
  const answerForm = document.querySelector(".assistant-form");
  const result = document.getElementById("assistant-result");
  const loading = document.querySelector(".assistant-loading");
  let submitting = false;

  questionInput?.addEventListener("input", () => {
    if (questionTransfer) questionTransfer.value = questionInput.value;
  });

  sourceSelect?.addEventListener("change", () => {
    if (askButton) askButton.disabled = submitting || !sourceSelect.value;
  });

  result?.addEventListener("click", (event) => {
    const link = event.target.closest('a[href^="#source-"]');
    if (!link) return;
    const source = document.getElementById(link.getAttribute("href").slice(1));
    if (source instanceof HTMLDetailsElement) source.open = true;
  });

  answerForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submitting) return;
    submitting = true;
    const data = new FormData(answerForm);
    askButton.disabled = true;
    loading.hidden = false;
    answerForm.setAttribute("aria-busy", "true");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 300000);
    try {
      const response = await fetch(answerForm.action, {
        method: "POST",
        body: data,
        signal: controller.signal,
      });
      if (!response.ok || !response.headers.get("content-type")?.includes("text/html")) {
        throw new Error(`Unexpected server response (${response.status}).`);
      }
      const page = new DOMParser().parseFromString(await response.text(), "text/html");
      const updatedResult = page.getElementById("assistant-result");
      if (!updatedResult) throw new Error("The server did not return an answer section.");
      result.innerHTML = updatedResult.innerHTML;
      const history = document.querySelector(".history-card");
      const updatedHistory = page.querySelector(".history-card");
      if (history && updatedHistory) history.innerHTML = updatedHistory.innerHTML;
    } catch (error) {
      console.error("Assistant request failed:", error);
      result.replaceChildren();
      const message = document.createElement("section");
      message.className = "card notice-card";
      message.setAttribute("role", "alert");
      message.textContent = error.name === "AbortError"
        ? "The request timed out. The server may still be processing it; check answer history before retrying."
        : "The answer could not be loaded. Please try again.";
      result.append(message);
    } finally {
      clearTimeout(timeout);
      submitting = false;
      loading.hidden = true;
      answerForm.removeAttribute("aria-busy");
      askButton.disabled = sourceSelect ? !sourceSelect.value : true;
    }
  });

  document.querySelectorAll("[data-example-question]").forEach((button) => {
    button.addEventListener("click", () => {
      const question = button.dataset.exampleQuestion || "";
      const targetTestId = button.dataset.testId || "";
      if (questionInput) questionInput.value = question;
      if (questionTransfer) questionTransfer.value = question;

      if (datasetSelect && targetTestId && datasetSelect.value !== targetTestId) {
        datasetSelect.value = targetTestId;
        datasetForm?.requestSubmit();
        return;
      }

      questionInput?.focus();
    });
  });
});
