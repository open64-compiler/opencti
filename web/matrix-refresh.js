"use strict";

const matrix = document.getElementById("matrix-results");
matrix.addEventListener("click", async event => {
    const button = event.target.closest("[data-dtm-cancel]");
    if (!button || !window.confirm("Cancel the queued or running tests in this dTM submission?")) return;
    const status = matrix.querySelector("[data-cancel-status]");
    const token = document.querySelector('meta[name="cti-browser-token"]')?.content;
    const intent = document.querySelector('meta[name="cti-browser-intent"]')?.content;
    if (!token || !intent) return;
    button.disabled = true;
    try {
        const response = await fetch("/v1/execution-providers/java-dtm/jobs/" + button.dataset.dtmCancel + "/cancel", {
            method: "POST", headers: {"Content-Type": "application/json", Authorization: "Bearer " + token,
                "X-CTI-Intent": intent}, body: "{}"
        });
        if (!response.ok) throw new Error((await response.json()).error?.message || "Cancellation failed.");
        status.textContent = "Cancellation requested.";
    } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
    }
});
async function refresh() {
    if (!matrix.querySelector("[data-refresh]")) return;
    if (!document.hidden && !matrix.contains(document.activeElement)) {
        try {
            const response = await fetch(location.href);
            if (response.ok) {
                const page = new DOMParser().parseFromString(await response.text(), "text/html");
                const updated = page.getElementById("matrix-results");
                if (updated && updated.innerHTML !== matrix.innerHTML && !matrix.contains(document.activeElement)) {
                    matrix.replaceChildren(...updated.childNodes);
                }
            }
        } catch {
            // Retain the last verified view until the service can be reached again.
        }
    }
    if (matrix.querySelector("[data-refresh]")) setTimeout(refresh, 4000);
}
setTimeout(refresh, 4000);
