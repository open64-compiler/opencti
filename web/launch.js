"use strict";
const find = id => document.getElementById(id);
const token = name => document.querySelector('meta[name="cti-browser-' + name + '"]').content;
const compiler = find("compiler");
const selected = new Set();
const pageSize = 15;
let tests = [], offset = 0, busy = false, pending = null;

async function api(path, body) {
    const options = body ? {
        method: "POST",
        headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token("token"), "X-CTI-Intent": token("intent")},
        body: JSON.stringify(body),
    } : {};
    const response = await fetch(path, options);
    const json = await response.json();
    if (!response.ok) throw new Error(json.error?.message || "OpenCTI request failed.");
    return json.data;
}

function compatible(test) { return test.compilers.includes(compiler.value); }

function error(message) {
    find("error").textContent = message;
    find("error").hidden = !message;
}

function selection() {
    find("selection-title").textContent = selected.size + (selected.size === 1 ? " test selected" : " tests selected");
    find("clear").disabled = busy || !selected.size;
    find("submit").disabled = busy || !selected.size || !compiler.value;
    find("selected").replaceChildren(...[...selected].map(id => {
        const item = document.createElement("li");
        item.textContent = id;
        return item;
    }));
}

function setChecked(id, checked) {
    if (checked && selected.size >= 40 && !selected.has(id)) {
        error("Choose up to 40 tests per submission.");
        return;
    }
    if (checked) selected.add(id);
    else selected.delete(id);
}

function render() {
    const target = find("group").value;
    const query = find("search").value.trim().toLowerCase();
    const rows = tests.filter(test => (!target || test.group === target)
        && (!query || test.id.toLowerCase().includes(query))
        && (!find("compatible").checked || compatible(test)));
    const page = rows.slice(offset, offset + pageSize);
    const eligible = page.filter(compatible);
    const table = find("tests");
    table.replaceChildren();
    for (const test of page) {
        const row = table.insertRow(), pick = row.insertCell(), details = row.insertCell(), status = row.insertCell();
        pick.className = "pick";
        const check = document.createElement("input");
        check.type = "checkbox";
        check.setAttribute("aria-label", "Select " + test.id);
        check.disabled = busy || !compatible(test);
        check.checked = selected.has(test.id);
        check.addEventListener("change", () => { error(""); setChecked(test.id, check.checked); render(); });
        pick.append(check);
        const name = document.createElement("span");
        name.className = "test-name";
        name.textContent = test.id.startsWith(test.group + "/") ? test.id.slice(test.group.length + 1) : test.id;
        const group = document.createElement("small");
        group.textContent = test.group;
        details.append(name, group);
        status.textContent = compatible(test) ? "Ready" : test.compilers.length ? "Other compiler" : "No launch plan";
        status.className = compatible(test) ? "ready" : "unavailable";
    }
    const all = find("select-page");
    all.disabled = busy || !eligible.length;
    all.checked = eligible.length > 0 && eligible.every(test => selected.has(test.id));
    all.indeterminate = !all.checked && eligible.some(test => selected.has(test.id));
    all.onchange = () => { error(""); eligible.forEach(test => setChecked(test.id, all.checked)); render(); };
    find("count").textContent = rows.length === tests.length ? tests.length + " tests" : rows.length + " of " + tests.length;
    find("page").textContent = rows.length ? (offset + 1) + "–" + (offset + page.length) + " of " + rows.length : "0 tests";
    find("empty").textContent = tests.length ? "No tests match these filters." : "No catalog entries are available.";
    find("empty").hidden = Boolean(rows.length);
    find("previous").disabled = offset === 0;
    find("next").disabled = offset + pageSize >= rows.length;
    selection();
}

function reset() { offset = 0; render(); }
function displayCompiler() {
    compiler.disabled = busy || !compiler.value;
    find("digest").textContent = compiler.value || "No retained compiler plans are configured.";
}

function showRuns(data) {
    find("runs").replaceChildren(...data.jobs.map(job => {
        const li = document.createElement("li");
        if (job.dashboard) {
            const link = document.createElement("a");
            link.href = job.dashboard;
            link.textContent = "Open dashboard";
            li.append(link, " · ");
        }
        li.append(job.error ? "Needs attention" : job.state);
        if (job.error) li.append(" · " + job.error);
        return li;
    }));
}

async function submit(event) {
    event.preventDefault();
    if (busy || !selected.size) return;
    const ids = [...selected].sort();
    const same = pending && pending.compiler === compiler.value && ids.join("\n") === pending.tests.join("\n");
    if (!same) pending = {request_id: crypto.randomUUID().replaceAll("-", ""), compiler: compiler.value, tests: ids};
    if (new TextEncoder().encode(JSON.stringify(pending)).length > 4096) {
        error("This selection is too large. Choose fewer tests.");
        return;
    }
    busy = true;
    error("");
    find("notice").textContent = "Submitting your selection…";
    displayCompiler();
    render();
    try {
        let data = await api("/v1/test-launch/submissions", pending);
        showRuns(data);
        find("notice").textContent = "Submitted. The dashboard link appears when the run is prepared.";
        while (data.jobs.some(job => !job.error && ["queued", "planned", "running"].includes(job.state))) {
            await new Promise(resolve => setTimeout(resolve, 1200));
            data = await api("/v1/test-launch/submissions/" + data.id);
            showRuns(data);
        }
        pending = null;
        if (data.jobs.length === 1 && !data.jobs[0].error) {
            location.assign(data.jobs[0].dashboard);
            return;
        }
        find("notice").textContent = data.jobs.some(job => job.error) ? "A run needs attention. See its status below." : "Runs finished.";
        selected.clear();
    } catch (failure) {
        find("notice").textContent = "";
        error(failure.message);
    } finally {
        busy = false;
        displayCompiler();
        render();
    }
}

find("search").addEventListener("input", reset);
find("group").addEventListener("change", reset);
find("compatible").addEventListener("change", reset);
compiler.addEventListener("change", () => {
    const available = new Set(tests.filter(compatible).map(test => test.id));
    for (const id of selected) if (!available.has(id)) selected.delete(id);
    displayCompiler();
    reset();
});
find("clear").addEventListener("click", () => { selected.clear(); render(); });
find("previous").addEventListener("click", () => { offset -= pageSize; render(); });
find("next").addEventListener("click", () => { offset += pageSize; render(); });
find("launch").addEventListener("submit", submit);

api("/v1/test-launch/catalog").then(data => {
    tests = data.tests;
    const compilers = data.compilers.sort((a, b) => a.label.localeCompare(b.label));
    compiler.replaceChildren(...compilers.map(item => new Option(item.label, item.id)));
    find("group").append(...[...new Set(tests.map(item => item.group))].map(group => new Option(group, group)));
    displayCompiler();
    render();
}).catch(failure => error(failure.message));
