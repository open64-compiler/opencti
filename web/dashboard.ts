type Campaign = {id: string; label: string; group: string};
type Comparison = {latest: number[] | null; previous: number[] | null};
type Regression = {reference: {revision: string; passed: number; failed: number} | null;
                   new_regressions: number; changed_failures: number; fixed: number};
type Run = {id: string; campaign_id: string; label: string; state: string; totals: number[] | null; slot?: string; started_at?: string;
            raw_counts?: number[]; normalization?: string; order?: number; compiler?: string; options?: Record<string, string>;
            log_digest?: string; regression?: Regression; approved_reference?: boolean};
type RemoteAttempt = {connection: string; last_contact?: string; collection: string; state?: string;
                      allocation?: string; cancel_requested?: boolean; job_id?: string; observation?: string;
                      last_observed?: string; missing?: string[]};
type Attempt = {remote?: RemoteAttempt; id: string; label: string; status: string; category: string; raw_tag?: string; expected_rejection?: boolean;
                baseline_id?: string; diagnostic_signal?: string; process_signal?: string;
                failure_returncode?: number; launcher_returncode?: number; process_returncode?: number;
                target?: string; test_scope?: string; provenance?: {source: string; sha256: string}};
type Page<T> = {items: T[]; total: number; next_offset: number | null};
type Artifact = {path: string; required: boolean; sha256: string | null};
type Preservation = {manifest_state: string; replay_state: string; missing: string[];
                     requirements: {name: string; sha256?: string; image_id?: string}[]; session_available: boolean;
                     replay_problem?: string; replay_phases?: string[]; portable_bundle?: boolean; session_kind?: string;
                     mounts: {id: string; destination: string; read_only: boolean}[]};
type Phase = {phase: string; recipe?: string; outcome?: string};
const get = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const input = (name: string) => get<HTMLSelectElement>(name);
const campaign = input("campaign"), run = input("run");
const next = get<HTMLButtonElement>("next-page"), previous = get<HTMLButtonElement>("previous-page");
const launch = get<HTMLButtonElement>("launch");
let campaigns: Campaign[] = [], comparison: Comparison | null = null;
let runRows: Run[] = [], offset = 0, nextOffset: number | null = null, launchId = "";
let runRequest = 0, attemptsRequest = 0, detailRequest = 0;
const sourcePrefix = /^\/sources\/[1-9][0-9]{0,5}\/$/.test(location.pathname) ? location.pathname.slice(0, -1) : "";

async function api<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(sourcePrefix + path, init);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error?.message || "OpenCTI request failed");
    return body.data;
}

function report(error: unknown) {
    const box = get("error");
    box.textContent = error instanceof Error ? error.message : "OpenCTI request failed";
    box.hidden = false;
}

function action(run: () => Promise<void>) {
    get("error").hidden = true;
    void run().catch(report);
}

function cell(row: HTMLTableRowElement, value: string | number | null | undefined) {
    const element = row.insertCell();
    element.textContent = value == null ? "—" : String(value);
    return element;
}

function option(value: string, label: string) {
    return new Option(label, value);
}

function link(text: string, path: string) {
    const anchor = document.createElement("a");
    anchor.textContent = text;
    anchor.href = path.startsWith("/") ? sourcePrefix + path : path;
    return anchor;
}

function statusLabel(value: string): string {
    return ({known: "Known failure", new: "New failure", unchanged: "Unchanged failure",
             changed_failure: "Changed failure", fixed: "Fixed",
             incomplete_unit: "Incomplete unit", inspection_only: "Inspection only"} as Record<string, string>)[value]
        || value.replaceAll("_", " ");
}

function countLabel(count: number, noun: string): string {
    return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function renderRuns() {
    const rows = get<HTMLTableSectionElement>("run-rows");
    rows.replaceChildren();
    for (const item of runRows) {
        const line = rows.insertRow();
        line.setAttribute("aria-selected", String(item.id === run.value));
        let label = item.slot ? item.label + " · " + item.slot : item.label;
        if (item.approved_reference) label += " · approved baseline";
        cell(line, null).replaceChildren(link(label, "/?run=" + item.id));
        cell(line, item.started_at);
        cell(line, item.normalization === "unreconciled" ? "Incomplete · unreconciled" : statusLabel(item.state));
        for (let i = 0; i < 3; i++) cell(line, item.totals?.[i]);
        const log = cell(line, null);
        if (item.log_digest) log.replaceChildren(link("Original log", "/v1/artifacts/" + item.log_digest));
    }
    const completed = runRows.filter(item => item.state === "completed" && item.totals);
    for (const [id, item] of [["current", completed[0]], ["previous", completed[1]]] as const) {
        const totals = item?.totals;
        get(id).textContent = totals ? totals[2] + " failed · " + totals[1] + " passed · " + totals[0] + " total" : "—";
    }
    const aggregate = get("aggregate");
    const reference = campaigns.find(item => item.id === campaign.value)?.group === "reference";
    aggregate.hidden = !reference || !comparison?.previous || !comparison?.latest;
    if (reference && comparison?.previous && comparison.latest) {
        const previous = comparison.previous, current = comparison.latest;
        aggregate.textContent = "Across reference campaigns: " + current[2] + "/" + current[0]
            + " latest failures · " + previous[2] + "/" + previous[0] + " previous failures";
    }
    const selected = runRows.find(item => item.id === run.value);
    const regression = get("regression-summary");
    const result = selected?.regression;
    const baseline = result?.reference;
    regression.hidden = !result;
    regression.textContent = baseline
        ? `Approved baseline ${baseline.revision.slice(0, 12)} · ${baseline.passed} passed · ${baseline.failed} failed`
            + ` · ${countLabel(result.new_regressions, "new regression")} · ${countLabel(result.changed_failures, "changed failure")} · ${result.fixed} fixed`
        : selected?.approved_reference ? "Approved baseline for future builds" : "No approved baseline at the time of this run";
    const context = [selected?.compiler, ...Object.entries(selected?.options ?? {}).map(([k, v]) => k + "=" + v)];
    if (selected?.normalization === "unreconciled") context.push("Raw legacy counts [" + selected.raw_counts?.join(" / ") + "]");
    get("context").textContent = context.filter(Boolean).join(" · ");
}

async function loadRuns(selected?: Run) {
    const request = ++runRequest;
    ++attemptsRequest;
    const page = await api<Page<Run>>("/v1/runs?limit=100&campaign=" + campaign.value);
    if (request !== runRequest) return;
    runRows = page.items;
    if (selected && !runRows.some(item => item.id === selected.id)) runRows.push(selected);
    run.replaceChildren(...runRows.map(item => option(item.id, item.label)));
    if (selected) run.value = selected.id;
    offset = 0;
    renderRuns();
    await loadAttempts();
}

async function loadAttempts() {
    const request = ++attemptsRequest;
    const query = new URLSearchParams({limit: input("limit").value, offset: String(offset), sort: input("sort").value});
    if (run.value) query.set("run", run.value);
    if (campaign.value) query.set("campaign", campaign.value);
    for (const filter of ["include", "exclude"]) {
        if (input(filter).value) query.set(filter, input(filter).value);
    }
    const page = await api<Page<Attempt>>("/v1/attempts?" + query);
    if (request !== attemptsRequest) return;
    const rows = get<HTMLTableSectionElement>("attempt-rows");
    rows.replaceChildren();
    for (const item of page.items) {
        const line = rows.insertRow();
        cell(line, null).replaceChildren(link(item.label, "#attempt-" + item.id));
        cell(line, statusLabel(item.status) + (item.expected_rejection ? " · expected rejection" : ""));
        cell(line, statusLabel(item.category));
        cell(line, item.raw_tag);
    }
    nextOffset = page.next_offset;
    next.disabled = nextOffset === null;
    previous.disabled = offset === 0;
    get("found").textContent = page.total ? (offset + 1) + "–" + (offset + page.items.length) + " of " + page.total : "0 attempts";
    get("empty").hidden = page.total !== 0;
}

function addField(target: HTMLElement, label: string, value?: string | number | null) {
    if (value == null) return;
    const term = document.createElement("dt"), description = document.createElement("dd");
    term.textContent = label;
    description.textContent = String(value);
    target.append(term, description);
}

function bullet(list: string, value: string) {
    const row = document.createElement("li");
    row.textContent = value;
    get(list).append(row);
}

async function previewArtifact(digest: string) {
    const response = await fetch(sourcePrefix + "/v1/artifacts/" + digest, {headers: {Range: "bytes=0-65535"}});
    if (!response.ok && response.status !== 416) throw new Error("Artifact preview is unavailable");
    const output = get("preview");
    output.textContent = response.status === 416 ? "(Empty artifact)" : await response.text();
    output.hidden = false;
    output.focus();
}

async function loadDetail(id: string) {
    const request = ++detailRequest;
    launch.disabled = true;
    launchId = "";
    get("launch-result").textContent = "";
    const base = "/v1/attempts/" + id;
    const [attempt, artifacts, preservation, phases, baseline] = await Promise.all([
        api<Attempt>(base), api<{entries: Artifact[]}>(base + "/artifacts"),
        api<Preservation>(base + "/preservation"), api<Page<Phase>>(base + "/phases"),
        api<{original: {label: string; sha256: string} | null}>(base + "/baseline"),
    ]);
    if (request !== detailRequest) return;
    get("detail").hidden = false;
    get("detail-heading").textContent = attempt.label;
    const fields = get("detail-fields");
    fields.replaceChildren();
    addField(fields, "Result tag", attempt.raw_tag);
    addField(fields, "Verdict", statusLabel(attempt.status));
    addField(fields, "Target", attempt.target);
    if (attempt.remote) {
        addField(fields, "Remote connection", attempt.remote.connection);
        addField(fields, "Last remote contact", attempt.remote.last_contact);
        addField(fields, "Slurm job", attempt.remote.job_id);
        addField(fields, "Slurm state", attempt.remote.state);
        addField(fields, "Slurm observation", attempt.remote.observation);
        addField(fields, "Last Slurm observation", attempt.remote.last_observed);
        addField(fields, "Allocation", attempt.remote.allocation);
        addField(fields, "Cancellation", attempt.remote.cancel_requested ? "Requested" : undefined);
        addField(fields, "Artifact collection", attempt.remote.collection);
        addField(fields, "Missing remote artifacts", attempt.remote.missing?.join(", ") || undefined);
    }
    addField(fields, "Test scope", attempt.test_scope);
    addField(fields, "Original baseline", attempt.baseline_id);
    addField(fields, "Baseline digest", baseline.original?.sha256);
    addField(fields, "Compiler diagnostic signal", attempt.diagnostic_signal);
    addField(fields, "Process termination signal", attempt.process_signal);
    addField(fields, "Compiler return code", attempt.failure_returncode);
    addField(fields, "Process return code", attempt.process_returncode);
    addField(fields, "Launcher return code", attempt.launcher_returncode);
    addField(fields, "Evidence", attempt.provenance?.source);
    get("preservation-state").textContent = statusLabel(preservation.replay_state) + " · manifest " + preservation.manifest_state;
    for (const field of ["requirements", "artifacts", "phases"]) get(field).replaceChildren();
    for (const missing of preservation.missing) bullet("requirements", "Missing: " + missing);
    for (const requirement of preservation.requirements) {
        bullet("requirements", "External prerequisite: " + requirement.name + " · " + (requirement.sha256 || requirement.image_id || ""));
    }
    for (const mount of preservation.mounts) {
        bullet("requirements", "Mount " + mount.id + " · " + mount.destination + " · "
               + (mount.read_only ? "read-only" : "private writable"));
    }
    if (preservation.replay_problem) bullet("requirements", preservation.replay_problem);
    if (preservation.replay_phases?.length) bullet("requirements", "Replay phases · " + preservation.replay_phases.join(", "));
    if (preservation.portable_bundle && !preservation.session_available)
        bullet("requirements", "Open the downloaded bundle with cti-session and the pinned runtime.");
    else if (!preservation.session_available) bullet("requirements", "Terminal binding unavailable for this attempt.");
    for (const phase of phases.items) {
        const recipe = phase.recipe ? " · " + phase.recipe : "";
        const outcome = phase.outcome && phase.outcome !== "recipe_retained" ? " · " + statusLabel(phase.outcome) : "";
        bullet("phases", phase.phase + recipe + outcome);
    }
    if (!phases.items.length) bullet("phases", "No retained phase recipe.");
    for (const item of artifacts.entries) {
        if (!item.sha256) {
            bullet("artifacts", item.path + " · missing");
            continue;
        }
        const digest = item.sha256;
        const row = document.createElement("li");
        row.append(link(item.path, "/v1/artifacts/" + digest));
        if (!item.path.endsWith(".tar.gz")) {
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = "Preview";
            button.addEventListener("click", () => action(() => previewArtifact(digest)));
            row.append(" ", button);
        }
        get("artifacts").append(row);
    }
    const bundle = get<HTMLAnchorElement>("bundle");
    bundle.hidden = !artifacts.entries.length;
    bundle.href = sourcePrefix + base + "/bundle";
    const portable = get<HTMLAnchorElement>("session-bundle");
    portable.hidden = !preservation.portable_bundle;
    portable.href = sourcePrefix + base + "/session-bundle";
    launchId = preservation.session_available ? id : "";
    launch.textContent = preservation.session_kind === "portable" ? "Open debugging session" : "Open in Terminal";
    launch.disabled = !launchId;
    get("launch-result").textContent = "";
    get("preview").hidden = true;
    get("detail").scrollIntoView();
}

async function launchSession() {
    if (!launchId) return;
    const token = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-token"]')?.content;
    const intent = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-intent"]')?.content;
    if (!token || !intent) throw new Error("Terminal launch is not configured");
    launch.disabled = true;
    try {
        const result = await api<{attach_command?: string}>("/v1/attempts/" + launchId + "/session", {
            method: "POST", headers: {Authorization: "Bearer " + token, "X-CTI-Intent": intent},
        });
        get("launch-result").textContent = result.attach_command || "Requested Terminal session.";
    } finally {
        launch.disabled = !launchId;
    }
}

async function detailFromHash() {
    const match = /^#attempt-([0-9a-f]{64})$/.exec(location.hash);
    if (match) await loadDetail(match[1]);
}

campaign.addEventListener("change", () => action(() => loadRuns()));
get("filters").addEventListener("submit", event => event.preventDefault());
get("filters").addEventListener("change", () => action(async () => {
    offset = 0;
    renderRuns();
    await loadAttempts();
}));
previous.addEventListener("click", () => action(async () => {
    offset = Math.max(0, offset - Number(input("limit").value));
    await loadAttempts();
}));
next.addEventListener("click", () => action(async () => {
    if (nextOffset !== null) {
        offset = nextOffset;
        await loadAttempts();
    }
}));
window.addEventListener("hashchange", () => action(detailFromHash));
launch.addEventListener("click", () => action(launchSession));
action(async () => {
    const runId = new URLSearchParams(location.search).get("run");
    const [list, totals, selected] = await Promise.all([
        api<Page<Campaign>>("/v1/campaigns?limit=100"), api<Comparison>("/v1/reference-comparison"),
        runId && /^[0-9a-f]{64}$/.test(runId) ? api<Run>("/v1/runs/" + runId) : undefined,
    ]);
    campaigns = list.items;
    if (selected && !campaigns.some(item => item.id === selected.campaign_id)) {
        campaigns.push(await api<Campaign>("/v1/campaigns/" + selected.campaign_id));
    }
    comparison = totals;
    campaign.replaceChildren(...campaigns.map(item => option(item.id, item.label)));
    if (selected) campaign.value = selected.campaign_id;
    await loadRuns(selected);
    await detailFromHash();
});
