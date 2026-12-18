"use strict";

const find = id => document.getElementById(id);
const token = name => document.querySelector('meta[name="cti-browser-' + name + '"]').content;
const machine = find("target");
const compiler = find("compiler");
const preset = find("preset");
const optimization = find("optimization");
const flags = find("flags");
const selected = new Set();
const groupExpansion = new Map();
const searchExpansion = new Map();
const groupLimit = 15;
const visibleByDefault = 16;
const selectionLimit = 40;
const query = new URLSearchParams(location.search);
const requested = query.get("test");
const binding = query.get("binding");
const sourceReview = query.get("source_review");
const linked = binding !== null || sourceReview !== null;
let catalog, offset = 0, busy = false, pending = null;
let testsById = new Map();
const baselines = find("compiler-baselines");
const baselineControls = [...baselines.querySelectorAll("input")];
let coverageSignature = "";
let savedGroups = [], groupsReady = false, savingGroup = false, pendingGroup = null;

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

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function checkbox(label, enabled, checked, change) {
    const box = element("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", label);
    box.disabled = !enabled;
    box.checked = checked;
    box.addEventListener("change", () => change(box.checked));
    return box;
}

function optionList(control, items, empty) {
    const previous = control.value;
    control.replaceChildren(...items.map(item => new Option(item.label, item.id)));
    if (!items.length) control.append(new Option(empty, ""));
    if (items.some(item => item.id === previous)) control.value = previous;
}

function reviewedChoice(choice) {
    return (binding === null || choice.binding === binding)
        && (sourceReview === null || choice.source_review === sourceReview);
}

function matches(test) {
    return test.choices.find(choice => choice.machine === machine.value
        && choice.compiler === compiler.value && choice.preset === preset.value
        && (test.id !== requested || reviewedChoice(choice)));
}

function error(message) {
    find("error").textContent = message;
    find("error").hidden = !message;
}

function currentTarget() {
    return catalog?.machines.find(item => item.id === machine.value);
}

function targetLabel(id) {
    return catalog.machines.find(item => item.id === id)?.label || id;
}

function caseStatus(test, choice) {
    if (catalog.catalog_only) return test.availability;
    if (test.id === requested && linked && !choice && (test.choices.length || test.git_source?.review !== sourceReview)) {
        return "The reviewed Add tests plan is unavailable with this selection. Recheck the enrollment catalog.";
    }
    const checks = test.checks || [];
    const current = checks.filter(check => check.machine === machine.value);
    const status = current.find(check => check.compiler === compiler.value && check.preset === preset.value)
        || current.find(check => check.compiler === compiler.value && !check.preset)
        || (!compiler.value && current.length === 1 ? current[0] : undefined);
    if (choice || (status && status.state !== "eligible")) return status?.message;

    if (test.choices.some(option => option.machine === machine.value)) {
        return "Choose a compatible compiler or options preset for this target.";
    }
    if (test.choices.length) {
        const targets = new Set(test.choices.map(option => targetLabel(option.machine)));
        return "Available with matching settings on " + [...targets].join(", ") + ".";
    }

    const reasons = new Set(checks.filter(check => check.state !== "eligible" && check.message)
        .map(check => targetLabel(check.machine) + " · " + check.message));
    return [...reasons].join(" · ") || test.availability || "No matching execution plan.";
}

function submitLabel() {
    return currentTarget()?.simulated ? "Submit demo run" : "Submit run";
}

function launchSelection() {
    const selection = {machine: machine.value, compiler: compiler.value, preset: preset.value,
        optimization: optimization.disabled && !busy ? "" : optimization.value,
        flags: flags.disabled && !busy ? "" : flags.value, tests: [...selected].sort()};
    const names = baselines.hidden ? [] : baselineControls.filter(item => item.checked).map(item => item.value);
    if (names.length) selection.comparison_baselines = names;
    if (binding !== null && selected.has(requested)) selection.binding = binding;
    const git = selection.tests.map(id => matches(testsById.get(id))).filter(choice => choice?.source_review);
    if (git.length) selection.git_bindings = git.map(choice => choice.binding).sort().join("");
    return selection;
}

async function boundSelection(selection) {
    if (!selection.git_bindings) return selection;
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(selection.git_bindings));
    return {...selection, git_bindings: Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("")};
}

function baselineControlsState() {
    baselines.hidden = !catalog || catalog.catalog_only || catalog.demo || !["local", "java-dtm"].includes(machine.value);
    for (const item of baselineControls) item.disabled = busy;
    const selection = launchSelection();
    find("baseline-coverage").disabled = busy || !selection.tests.length || !selection.compiler
        || !selection.comparison_baselines?.length;
    if (coverageSignature !== JSON.stringify(selection)) {
        coverageSignature = "";
        find("baseline-status").replaceChildren();
    }
}

async function checkBaselines() {
    const selection = launchSelection();
    const signature = JSON.stringify(selection);
    coverageSignature = signature;
    find("baseline-status").textContent = "Checking baseline coverage…";
    try {
        const result = await api("/v1/test-launch/baseline-preview", await boundSelection(selection));
        if (coverageSignature !== signature) return;
        const notes = [];
        for (const alias of selection.comparison_baselines) {
            const references = result.jobs.map(job => job.references[alias]);
            const versions = [...new Set(references.map(ref => ref.version).filter(Boolean))];
            const states = references.flatMap(ref => Object.values(ref.cases));
            const matched = states.filter(status => status === "matched").length;
            const incompatible = states.filter(status => status === "incompatible").length;
            const missing = states.filter(status => status === "missing").length;
            const gaps = (incompatible ? " · " + incompatible + " incompatible" : "")
                + (missing ? " · " + missing + " without a reference" : "");
            notes.push(element("p", alias + " · " + (versions.join(", ") || "No matching reference")
                + " · " + matched + " of " + selection.tests.length + " comparable" + gaps));
        }
        find("baseline-status").replaceChildren(...notes);
    } catch (failure) {
        if (coverageSignature === signature) find("baseline-status").textContent = failure.message;
    }
}

function selectionControls() {
    const groups = new Set([...selected].map(id => testsById.get(id).group));
    const count = selected.size;
    find("count").textContent = count + " selected";
    find("selection-title").textContent = count ? count + (count === 1 ? " test" : " tests") + " across "
        + groups.size + (groups.size === 1 ? " group" : " groups") : "0 tests selected";
    find("clear").disabled = busy || !count;
    find("submit").disabled = busy || savingGroup || !count || !compiler.value;
    if (!busy) find("submit").textContent = preset.value.startsWith("Compile only · ")
        ? "Submit compile-only run" : submitLabel();
    find("name-selection").disabled = !groupsReady || busy || savingGroup || !count;
    find("save-group").disabled = savingGroup || !count || !find("group-name").value.trim();
    machine.disabled = busy || !machine.value;
    compiler.disabled = busy || !compiler.value;
    preset.disabled = busy;
    const editable = Boolean(compiler.value) && (!count || [...selected].every(id => matches(testsById.get(id))?.editable));
    if (!editable && !busy) {
        optimization.value = "";
        flags.value = "";
    }
    optimization.disabled = busy || !editable;
    flags.disabled = busy || !editable;
    find("flags-hint").textContent = !editable ? "This selection takes its flags from its retained recipe."
        : currentTarget()?.flags_hint || "Use flags supported by the selected compiler.";
    baselineControlsState();
}

function selectTests(ids, checked) {
    if (checked && new Set([...selected, ...ids]).size > selectionLimit) {
        error("Choose up to 40 tests per submission. Select individual tests to narrow this group.");
    } else {
        error("");
        for (const id of ids) {
            if (checked) selected.add(id);
            else selected.delete(id);
        }
    }
    render();
}

function groupCard(group, rows, position, filtering, saved = null) {
    const name = saved?.name ?? group;
    const expansionKey = saved ? "saved:" + saved.id : group;
    const expansion = filtering && !saved ? searchExpansion : groupExpansion;
    const ids = rows.filter(matches).map(test => test.id);
    const count = ids.filter(id => selected.has(id)).length;
    const allRunnable = !saved || ids.length === rows.length;
    const all = allRunnable && ids.length > 0 && count === ids.length;
    const section = element("section", undefined, "launch-group");
    if (saved) section.id = "saved-test-group-" + saved.id;
    const bar = element("div", undefined, "launch-group-bar" + (count ? " chosen" : ""));
    const label = element("label");
    const groupLabel = (filtering ? "Select matching tests in " : "Select all tests in ") + name;
    const groupBox = checkbox(groupLabel, !busy && allRunnable && ids.length > 0, all, checked => selectTests(ids, checked));
    groupBox.indeterminate = count > 0 && !all;
    label.append(groupBox, element("span", name));
    const list = element("div", undefined, "launch-cases");
    list.id = "launch-cases-" + position;
    list.hidden = !(expansion.get(expansionKey) ?? (rows.length <= visibleByDefault));
    const action = list.hidden ? "Show tests" : "Hide tests";
    const toggle = element("button", action, "launch-group-toggle");
    toggle.id = "launch-group-toggle-" + position;
    toggle.type = "button";
    toggle.setAttribute("aria-label", action + " in " + name);
    toggle.setAttribute("aria-controls", list.id);
    toggle.setAttribute("aria-expanded", String(!list.hidden));
    toggle.addEventListener("click", () => {
        expansion.set(expansionKey, list.hidden);
        render();
    });
    const countLabel = ids.length + " of " + rows.length + " runnable";
    const countText = count && allRunnable ? count + " of " + ids.length + " selected" : countLabel;
    const controls = element("div", undefined, "launch-group-controls");
    controls.append(element("small", countText), toggle);
    bar.append(label, controls);
    section.append(bar, list);
    if (!list.hidden) {
        for (const test of rows) {
            const item = element("label", undefined, "launch-case");
            const choice = matches(test);
            const enabled = Boolean(choice);
            const prefix = test.group + "/";
            const title = test.label && test.label !== test.id ? test.label : test.id.startsWith(prefix) ? test.id.slice(prefix.length) : test.id;
            const caption = element("span", undefined, "launch-case-content");
            caption.append(element("span", title, "launch-case-name"));
            if (saved && test.group && title !== test.id) caption.append(element("small", test.group, "saved-test-path"));
            const itemLabel = "Select " + test.id + (saved ? " in " + name : "");
            item.append(checkbox(itemLabel, !busy && enabled, selected.has(test.id),
                checked => selectTests([test.id], checked)), caption);
            const message = caseStatus(test, choice);
            if (message) caption.append(element("small", message, "launch-case-status"));
            const build = !busy && choice?.scope !== "compile-only"
                && test.choices.find(option => option.scope === "compile-only" && (test.id !== requested || reviewedChoice(option)));
            if (build) {
                const button = element("button", "Use compile only");
                button.type = "button";
                button.setAttribute("aria-label", "Use compile only for " + test.id);
                button.addEventListener("click", event => {
                    event.preventDefault();
                    machine.value = build.machine;
                    updateFilters();
                    compiler.value = build.compiler;
                    updateFilters();
                    preset.value = build.preset;
                    selected.clear();
                    selected.add(test.id);
                    optimization.value = "";
                    flags.value = "";
                    reset();
                });
                caption.append(button);
            }
            list.append(item);
        }
    }
    return section;
}

function render() {
    if (!catalog) return;
    const query = find("search").value.trim().toLowerCase();
    const availability = find("availability").value;
    const groups = new Map();
    let matchingCount = 0;
    let runnableCount = 0;
    const panel = find("groups");
    const savedPanel = find("saved-groups");
    const focusedPanel = [panel, savedPanel].find(container => container.contains(document.activeElement));
    const focused = focusedPanel ? document.activeElement : null;
    for (const test of catalog.tests) {
        if (query && ![test.id, test.label || "", test.group].some(value => value.toLowerCase().includes(query))) continue;
        const runnable = Boolean(matches(test));
        if (availability === "runnable" && !runnable) continue;
        if (availability === "unavailable" && test.choices.length) continue;
        if (availability === "compile-only" && !test.choices.some(choice => choice.scope === "compile-only")) continue;
        if (!groups.has(test.group)) groups.set(test.group, []);
        groups.get(test.group).push(test);
        matchingCount++;
        if (runnable) runnableCount++;
    }
    find("catalog-count").textContent = matchingCount.toLocaleString() + (matchingCount === 1 ? " test" : " tests")
        + " · " + runnableCount.toLocaleString() + " runnable with these settings";
    const visible = [...groups].slice(offset, offset + groupLimit);
    panel.replaceChildren(...visible.map(([group, rows], index) => groupCard(group, rows, offset + index, Boolean(query))));
    savedPanel.replaceChildren(...savedGroups.map(saved => {
        const rows = saved.tests.map(id => testsById.get(id) ?? {id, group: "", choices: []});
        return groupCard("", rows, "saved-" + saved.id, false, saved);
    }));
    find("saved-groups-panel").hidden = savedGroups.length === 0;
    if (focused?.id) {
        find(focused.id)?.focus();
    } else if (focused) {
        const label = focused.getAttribute("aria-label");
        [...focusedPanel.querySelectorAll("[aria-label]")].find(control => control.getAttribute("aria-label") === label)?.focus();
    }
    find("empty").hidden = Boolean(groups.size);
    find("empty").textContent = "No tests match the current filters.";
    find("pager").hidden = groups.size <= groupLimit;
    find("previous").disabled = offset === 0;
    find("next").disabled = offset + groupLimit >= groups.size;
    find("page").textContent = (offset + 1) + "–" + (offset + visible.length) + " of " + groups.size + " groups";
    selectionControls();
}

function reset() { offset = 0; render(); }

function updateFilters() {
    find("submit").textContent = submitLabel();
    const target = currentTarget();
    find("check-worker").hidden = catalog.catalog_only || !target?.probe_url;
    find("optimization-field").hidden = Boolean(target?.simulated);
    find("flags-field").hidden = Boolean(target?.simulated);
    find("platform").textContent = target?.platform || "";
    optionList(compiler, catalog.compilers.filter(item => item.machine === machine.value), "No compiler configured");
    const profile = catalog.compilers.find(item => item.machine === machine.value && item.id === compiler.value);
    const status = [profile?.connection?.message || target?.status?.message, profile?.status?.message,
        ...(catalog.inventory_problems || [])];
    find("worker-status").textContent = [...new Set(status.filter(Boolean))].join(" ");

    const presets = new Set([catalog.default_preset]);
    for (const test of catalog.tests) {
        for (const choice of test.choices) {
            if (choice.machine === machine.value && choice.compiler === compiler.value) presets.add(choice.preset);
        }
    }
    optionList(preset, [...presets].map(name => ({id: name, label: name})), "");
    find("preset-field").hidden = presets.size <= 1;
    for (const id of selected) if (!matches(testsById.get(id))) selected.delete(id);
    reset();
}

function groupError(message) {
    find("group-error").textContent = message;
    find("group-error").hidden = !message;
}

function groupStatus(message) {
    find("group-status").textContent = message;
    find("group-status").hidden = !message;
}

async function saveGroup() {
    const name = find("group-name").value.trim();
    if (busy || savingGroup || !name || !selected.size) return;
    const selection = {name, tests: [...selected].sort()};
    const signature = JSON.stringify(selection);
    if (!pendingGroup || pendingGroup.signature !== signature) {
        pendingGroup = {signature, id: crypto.randomUUID().replaceAll("-", "")};
    }
    savingGroup = true;
    groupError("");
    find("group-name").disabled = true;
    find("cancel-group").disabled = true;
    selectionControls();
    let saved;
    try {
        saved = await api("/v1/test-launch/groups", {request_id: pendingGroup.id, ...selection});
        savedGroups = [...savedGroups.filter(group => group.id !== saved.id), saved]
            .sort((left, right) => left.name.localeCompare(right.name));
        pendingGroup = null;
        find("group-editor").hidden = true;
        find("group-name").value = "";
        groupStatus("Saved “" + saved.name + "”.");
    } catch (failure) {
        groupError(failure.message);
    } finally {
        savingGroup = false;
        find("group-name").disabled = false;
        find("cancel-group").disabled = false;
        render();
        if (saved) find("saved-test-group-" + saved.id).querySelector("button").focus();
        else find("group-name").focus();
    }
}

function receipt(id) {
    if (!id) return;
    const url = "/run-matrix?view=times&submission=" + encodeURIComponent(id);
    find("matrix-link").href = url;
    find("receipt-text").textContent = "Run submitted.";
    find("receipt").hidden = false;
}

async function submit(event) {
    event.preventDefault();
    if (busy || savingGroup || !selected.size) return;
    const request = launchSelection();
    const signature = JSON.stringify(request);
    if (!pending || pending.signature !== signature) {
        pending = {signature, id: crypto.randomUUID().replaceAll("-", "")};
    }
    busy = true;
    error("");
    find("receipt").hidden = true;
    find("submit").textContent = "Submitting…";
    render();
    try {
        const body = {request_id: pending.id, ...await boundSelection(request)};
        if (new TextEncoder().encode(JSON.stringify(body)).length > 4096) {
            throw new Error("This selection is too large. Choose fewer tests.");
        }
        const data = await api(currentTarget()?.submission_url || "/v1/test-launch/submissions", body);
        pending = null;
        receipt(data.id);
    } catch (failure) {
        error(failure.message);
    } finally {
        busy = false;
        find("submit").textContent = submitLabel();
        render();
    }
}

find("search").addEventListener("input", () => {
    searchExpansion.clear();
    reset();
});
find("search").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) event.preventDefault();
});
find("availability").addEventListener("change", reset);
machine.addEventListener("change", () => {
    optimization.value = "";
    flags.value = "";
    error("");
    updateFilters();
});
for (const control of [compiler, preset]) {
    control.addEventListener("change", () => { error(""); updateFilters(); });
}
find("clear").addEventListener("click", () => { selected.clear(); error(""); render(); });
find("name-selection").addEventListener("click", () => {
    groupStatus("");
    groupError("");
    find("group-editor").hidden = false;
    find("group-name").focus();
});
find("group-name").addEventListener("input", selectionControls);
find("group-name").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        saveGroup();
    }
});
find("save-group").addEventListener("click", saveGroup);
find("cancel-group").addEventListener("click", () => {
    find("group-editor").hidden = true;
    find("group-name").value = "";
    selectionControls();
    find("name-selection").focus();
});
find("previous").addEventListener("click", () => { offset -= groupLimit; render(); });
find("next").addEventListener("click", () => { offset += groupLimit; render(); });
find("launch").addEventListener("submit", submit);
find("baseline-coverage").addEventListener("click", () => void checkBaselines());
for (const field of [optimization, flags, ...baselineControls]) {
    field.addEventListener("input", baselineControlsState);
}

const classicSchedule = query.get("classic");
const classicReview = classicSchedule
    ? api("/v1/classic-launch/" + encodeURIComponent(classicSchedule)).catch(failure => ({error: failure.message}))
    : Promise.resolve(null);

Promise.all([api("/v1/test-launch/catalog"), classicReview]).then(([data, review]) => {
    catalog = data;
    if (data.demo) {
        find("launch-intro").textContent = "Demo builds produce simulated results. Retained tests and configured workers are also listed.";
    }
    testsById = new Map(data.tests.map(test => [test.id, test]));
    if (requested && testsById.has(requested)) {
        find("search").value = requested;
        searchExpansion.set(testsById.get(requested).group, true);
    }
    optionList(machine, data.machines, "No target machine configured");
    if (data.default_machine && data.machines.some(item => item.id === data.default_machine)) {
        machine.value = data.default_machine;
    }
    if (linked) {
        const test = testsById.get(requested);
        const option = test?.choices.find(reviewedChoice);
        if (option) {
            machine.value = option.machine;
            updateFilters();
            compiler.value = option.compiler;
            updateFilters();
            preset.value = option.preset;
            find("launch-intro").textContent = "The reviewed Add tests plan is selected. Check the test before submitting.";
        } else if (sourceReview !== null && test?.git_source?.review === sourceReview && !test.choices.length) {
            find("launch-intro").textContent = test.availability;
        } else {
            error("The linked Add tests plan is unavailable. Recheck the enrollment catalog.");
        }
    } else if (review && !review.error) {
        machine.value = review.machine;
        updateFilters();
        compiler.value = review.compiler;
        updateFilters();
        preset.value = review.preset;
        const eligible = review.tests.filter(id => testsById.has(id) && matches(testsById.get(id)));
        if (eligible.length !== review.tests.length) {
            find("launch-intro").textContent = "Some tests in this Classic campaign are unavailable. Review the worker status.";
        } else {
            find("launch-intro").textContent = review.title + " · Approved plan " + review.plan_id.slice(0, 12)
                + ". Review the selection before submitting.";
            if (eligible.length <= selectionLimit &&
                new TextEncoder().encode(JSON.stringify(eligible)).length <= 3000) {
                for (const id of eligible) {
                    selected.add(id);
                    groupExpansion.set(testsById.get(id).group, true);
                }
            } else {
                find("launch-intro").textContent += " Select a smaller batch to submit.";
            }
        }
    } else if (review?.error) {
        error(review.error);
    }
    updateFilters();
}).catch(failure => {
    find("empty").textContent = "The test catalog is unavailable.";
    error(failure.message);
});


api("/v1/test-launch/groups").then(data => {
    savedGroups = data.groups;
    groupsReady = true;
    render();
}).catch(failure => groupStatus("Saved test groups are unavailable. " + failure.message));

find("check-worker").addEventListener("click", async () => {
    const endpoint = catalog?.catalog_only ? undefined : currentTarget()?.probe_url;
    if (!endpoint) return;
    find("check-worker").disabled = true;
    try {
        await api(endpoint, compiler.value ? {compiler: compiler.value} : {});
        const refreshed = await api("/v1/test-launch/catalog");
        const previous = new Map([...selected].map(id => [id, matches(testsById.get(id))?.binding]));
        catalog = refreshed;
        testsById = new Map(catalog.tests.map(test => [test.id, test]));
        for (const [id, digest] of previous) {
            if (!testsById.has(id) || matches(testsById.get(id))?.binding !== digest) {
                selected.delete(id);
                error("A selected plan changed. Review the refreshed catalog and select the test again.");
            }
        }
        updateFilters();
    } catch (failure) { error(failure.message); }
    finally {find("check-worker").disabled = false;}
});
