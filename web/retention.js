"use strict";

const find = id => document.getElementById(id);
const before = find("before");
const confirm = find("confirm");
const apply = find("apply");
const preview = find("retention-preview");
let reviewed;
let busy = false;

const past = new Date();
past.setDate(past.getDate() - 30);
before.value = [past.getFullYear(), past.getMonth() + 1, past.getDate()]
    .map(part => String(part).padStart(2, "0")).join("-");

function message(id, text) {
    const node = find(id);
    node.textContent = text;
    node.hidden = !text;
}

function controls() {
    before.disabled = busy;
    confirm.disabled = busy;
    find("preview").disabled = busy;
    apply.disabled = busy || !reviewed?.runs || !confirm.checked;
}

async function request(action, body) {
    const token = name => document.querySelector('meta[name="cti-browser-' + name + '"]').content;
    const response = await fetch("/v1/admin/retention/" + action, {
        method: "POST",
        headers: {"Content-Type":"application/json", "Authorization":"Bearer " + token("token"), "X-CTI-Intent":token("intent")},
        body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message || "Results retention request failed.");
    return result.data;
}

function size(bytes) {
    if (bytes < 1024) return bytes.toLocaleString() + " bytes";
    let value = bytes / 1024;
    const units = ["KiB", "MiB", "GiB", "TiB"];
    let unit = 0;
    while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit++;
    }
    return value.toLocaleString(undefined, {maximumFractionDigits: 1}) + " " + units[unit];
}

function show(report) {
    find("run-count").textContent = report.runs.toLocaleString();
    find("artifact-count").textContent = report.objects.toLocaleString();
    find("artifact-bytes").textContent = size(report.bytes);
    find("prune-rows").replaceChildren(...report.samples.map(run => {
        const row = document.createElement("tr");
        const link = document.createElement("a");
        link.href = "/?run=" + encodeURIComponent(run.id);
        link.textContent = run.label;
        row.insertCell().append(link);
        row.insertCell().textContent = run.started_at;
        return row;
    }));
    find("prune-list").hidden = !report.samples.length;
    find("prune-confirmation").hidden = !report.runs;
    find("nothing-to-prune").hidden = Boolean(report.runs);
    message("prune-list-note", report.samples.length < report.runs
        ? "Showing " + report.samples.length + " of " + report.runs + " eligible runs." : "");
    find("apply").textContent = "Prune " + report.runs + (report.runs === 1 ? " run" : " runs");
    preview.hidden = false;
}

function clearPreview() {
    reviewed = undefined;
    preview.hidden = true;
    confirm.checked = false;
}

before.addEventListener("input", () => {
    clearPreview();
    message("error", "");
    message("retention-status", "");
    controls();
});
confirm.addEventListener("change", controls);
find("prune-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (busy) return;
    clearPreview();
    message("error", "");
    message("retention-status", "Checking retained runs…");
    busy = true;
    controls();
    try {
        reviewed = await request("preview", {before: before.value});
        show(reviewed);
        message("retention-status", "");
    } catch (error) {
        message("retention-status", "");
        message("error", error.message);
    } finally {
        busy = false;
        controls();
    }
});
apply.addEventListener("click", async () => {
    if (busy || !reviewed?.runs || !confirm.checked) return;
    busy = true;
    message("error", "");
    message("retention-status", "Pruning the reviewed runs…");
    controls();
    try {
        const result = await request("apply", {before: reviewed.before, preview_id: reviewed.preview_id});
        clearPreview();
        message("retention-status", "Pruned " + result.runs + (result.runs === 1 ? " run" : " runs")
            + " and reclaimed " + size(result.bytes) + " in artifacts.");
    } catch (error) {
        message("retention-status", "");
        message("error", error.message);
    } finally {
        busy = false;
        controls();
    }
});
