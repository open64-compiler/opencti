"use strict";

const matrix = document.getElementById("matrix-results");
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
