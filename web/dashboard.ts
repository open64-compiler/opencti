type Campaign = {id: string; label: string; group: string};
type Comparison = {latest: number[] | null; previous: number[] | null};
type Regression = {reference: {revision: string; passed: number; failed: number} | null;
                   new_regressions: number; changed_failures: number; fixed: number};
type Run = {id: string; campaign_id: string; label: string; state: string; totals: number[] | null; slot?: string; started_at?: string;
            presentation?: {label: string; complete: boolean; totals: number[] | null; observed_totals: number[] | null; issues: string[]};
            test_groups?: string[]; worker_image?: string;
            raw_counts?: number[]; normalization?: string; order?: number; compiler?: string; options?: Record<string, string>;
            log_digest?: string; regression?: Regression; approved_reference?: boolean; baseline_comparison?: string};
type RemoteAttempt = {connection: string; last_contact?: string; collection: string; state?: string;
                      allocation?: string; cancel_requested?: boolean; job_id?: string; observation?: string;
                      last_observed?: string; missing?: string[]};
type Attempt = {remote?: RemoteAttempt; h20_replay?: boolean; native_rerun?: boolean; rerun_of_attempt?: string; id: string; label: string; status: string; category: string; raw_tag?: string; expected_rejection?: boolean;
                campaign_id: string; run_id: string; test: string;
                annotated_known?: boolean; regression?: boolean;
                failure_signature?: {version: number; sha256: string; phase: string};
                crash?: {signal: string; artifact?: string; unavailable?: string; compiler: {path: string; sha256?: string}};
                matched_failure_rule?: {reviewer: string; reason: string};
                baseline_id?: string; diagnostic_signal?: string; process_signal?: string;
                failure_returncode?: number; launcher_returncode?: number; process_returncode?: number;
                target?: string; test_scope?: string; provenance?: {source: string; sha256: string}};
type Page<T> = {items: T[]; total: number; next_offset: number | null};
type Artifact = {path: string; required: boolean; sha256: string | null};
type Evidence = {harness: string | null; replay: string;
                 context: Record<string, {state: string; references: {name: string}[]}>};
type Preservation = {manifest_state: string; replay_state: string; missing: string[];
                     requirements: {name: string; sha256?: string; image_id?: string}[]; session_available: boolean;
                     evidence?: Evidence; replay_problem?: string; replay_phases?: string[]; portable_bundle?: boolean; session_kind?: string;
                     mounts: {id: string; destination: string; read_only: boolean}[]};
type NativeRerun = {test: string; image: string; baseline: string | null; editable: boolean;
                    flags: string; review: string; phases: {name: string; argv: string[][]}[]};
let nativeRerun: {url: string; ticket: string; review: string} | null = null;
const rerunForm = () => get<HTMLFormElement>("native-rerun-form");
const rerunFlags = () => get<HTMLInputElement>("native-rerun-flags");
const rerunSubmit = () => get<HTMLButtonElement>("native-rerun-submit");
type H20Replay = {ready: boolean; problems: string[]};
type Phase = {phase: string; recipe?: string; outcome?: string; order?: number; elapsed_ms?: number};
type FailureNote = {known: boolean; version: number; author: string; comment: string; recorded_at: string};
type NoteHistory = {current: FailureNote | null; recent_edits: FailureNote[]};
const get = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const input = (name: string) => get<HTMLSelectElement>(name);
const campaign = input("campaign"), run = input("run");
const next = get<HTMLButtonElement>("next-page"), previous = get<HTMLButtonElement>("previous-page");
const launch = get<HTMLButtonElement>("launch");
const h20ReplayButton = get<HTMLButtonElement>("h20-replay-submit");
let h20ReplaySelection: {attempt: string; ticket: string} | null = null;
const annotationEditor = get<HTMLFormElement>("annotation-editor");
const markAnnotation = get<HTMLButtonElement>("mark-annotation");
const withdrawAnnotation = get<HTMLButtonElement>("withdraw-annotation");
const annotationAuthor = get<HTMLInputElement>("annotation-author");
const annotationComment = get<HTMLTextAreaElement>("annotation-comment");
const annotationEnabled = Boolean(document.querySelector('meta[name="cti-failure-annotations"]'));
let annotationSelection: {id: string; version: number} | null = null;
let campaigns: Campaign[] = [], comparison: Comparison | null = null;
let runRows: Run[] = [], offset = 0, nextOffset: number | null = null, launchId = "";
let runRequest = 0, attemptsRequest = 0, detailRequest = 0;
const sourcePrefix = /^\/sources\/[1-9][0-9]{0,5}\/$/.test(location.pathname) ? location.pathname.slice(0, -1) : "";
const dashboardQuery = new URLSearchParams(location.search);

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
    if (typeof value !== "string") return "Unknown";
    return ({known: "Known failure", new: "New failure", unchanged: "Unchanged failure",
             changed_failure: "Changed failure", fixed: "Fixed",
             incomplete_unit: "Incomplete unit", inspection_only: "Inspection only"} as Record<string, string>)[value]
        || value.replaceAll("_", " ");
}

function countLabel(count: number, noun: string): string {
    return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function runPresentation(item: Run): NonNullable<Run["presentation"]> {
    if (item.presentation) return item.presentation;
    // A running older service can serve the updated static UI before restart.
    const totals = item.totals;
    const coherent = Array.isArray(totals) && totals.length === 3
        && totals.every(value => typeof value === "number" && Number.isInteger(value) && value >= 0)
        && totals[0] === totals[1] + totals[2];
    const complete = item.state === "completed" && coherent && item.normalization !== "unreconciled";
    return {label: item.state === "completed" && !complete ? "Needs reconciliation" : statusLabel(item.state),
            complete, totals: complete ? totals : null, observed_totals: coherent ? totals : null,
            issues: item.normalization === "unreconciled" ? ["Recorded counts have not been reconciled."] : []};
}

function renderRuns() {
    const rows = get<HTMLTableSectionElement>("run-rows");
    rows.replaceChildren();
    for (const item of runRows) {
        const line = rows.insertRow();
        line.setAttribute("aria-selected", String(item.id === run.value));
        let label = item.slot ? item.label + " · " + item.slot : item.label;
        if (item.approved_reference) label += " · approved baseline";
        const progress = link("Progress", "/run-progress?run=" + item.id);
        progress.setAttribute("aria-label", "Run progress for " + label);
        cell(line, null).replaceChildren(link(label, "/?run=" + item.id), document.createTextNode(" · "), progress);
        cell(line, item.started_at);
        const presentation = runPresentation(item);
        cell(line, presentation.label);
        for (let i = 0; i < 3; i++) cell(line, presentation.totals?.[i]);
        const log = cell(line, null);
        if (item.log_digest) log.replaceChildren(link("Original log", "/v1/artifacts/" + item.log_digest));
    }
    const completed = runRows.filter(item => runPresentation(item).complete);
    for (const [id, item] of [["current", completed[0]], ["previous", completed[1]]] as const) {
        const totals = item ? runPresentation(item).totals : null;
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
    const report = get("named-baseline-report");
    report.hidden = !selected?.baseline_comparison;
    if (selected?.baseline_comparison) report.setAttribute("href", sourcePrefix + selected.baseline_comparison);
    const regression = get("regression-summary");
    const result = selected?.regression;
    const baseline = result?.reference;
    regression.hidden = !result;
    regression.textContent = baseline
        ? `Approved baseline ${baseline.revision.slice(0, 12)} · ${baseline.passed} passed · ${baseline.failed} failed`
            + ` · ${countLabel(result.new_regressions, "new regression")} · ${countLabel(result.changed_failures, "changed failure")} · ${result.fixed} fixed`
        : selected?.approved_reference ? "Approved baseline for future builds" : "No approved baseline at the time of this run";
    const context = [selected?.compiler, selected?.worker_image, ...(selected?.test_groups ?? []),
                     ...Object.entries(selected?.options ?? {}).map(([k, v]) => k + "=" + v)];
    if (selected?.normalization === "unreconciled") context.push("Raw legacy counts [" + selected.raw_counts?.join(" / ") + "]");
    const presentation = selected ? runPresentation(selected) : null;
    if (presentation && !presentation.complete && presentation.observed_totals)
        context.push("Observed counts [" + presentation.observed_totals.join(" / ") + "] · not final");
    context.push(...(presentation?.issues ?? []));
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
    const knownReport = get<HTMLAnchorElement>("known-report");
    knownReport.hidden = !run.value;
    knownReport.href = sourcePrefix + "/v1/runs/" + run.value + "/known-failures";
    const query = new URLSearchParams({limit: input("limit").value, offset: String(offset), sort: input("sort").value});
    if (run.value) query.set("run", run.value);
    if (campaign.value) query.set("campaign", campaign.value);
    const group = run.value === dashboardQuery.get("run") ? dashboardQuery.get("test_group") : null;
    if (group) query.set("test_group", group);
    get("attempts-heading").textContent = group ? `Attempts · ${group}` : "Attempts";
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
        const classification = cell(line, item.annotated_known ? "Marked known" : statusLabel(item.category));
        if (item.regression) {
            const label = document.createElement("span");
            label.className = "regression-label";
            label.textContent = "Regression";
            classification.append(" · ", label);
        }
        const result = cell(line, item.raw_tag);
        if (item.status === "failed") result.append(" · ", link("Triage", "/triage?attempt=" + item.id));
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

let artifactRequest = 0;
let artifactSelection: {digest: string; path: string; tail: boolean} | null = null;
let previewText = "", expectedText: string | null = null;

function resetPreview() {
    ++artifactRequest;
    artifactSelection = null;
    previewText = "";
    expectedText = null;
    get("artifact-viewer").hidden = true;
    get("preview").hidden = true;
    get("baseline-pane").hidden = true;
    get<HTMLButtonElement>("preview-compare").disabled = true;
    get<HTMLInputElement>("preview-filter").value = "";
}

function filterPreview() {
    const needle = get<HTMLInputElement>("preview-filter").value.toLocaleLowerCase();
    const filtered = (value: string) => needle ? value.split("\n").filter(line => line.toLocaleLowerCase().includes(needle)).join("\n") : value;
    get("preview").textContent = filtered(previewText) || (needle ? "(No matching lines in this range)" : "(Empty artifact)");
    get("baseline-preview").textContent = expectedText === null ? "" : filtered(expectedText) || "(No matching lines in this range)";
}

async function artifactText(digest: string, tail: boolean) {
    const response = await fetch(sourcePrefix + "/v1/artifacts/" + digest,
                                 {headers: {Range: tail ? "bytes=-65536" : "bytes=0-65535"}});
    if (response.status === 416) return {text: "", range: "Empty artifact"};
    if (!response.ok) throw new Error("Saved artifact unavailable or could not be verified; other retained evidence remains accessible.");
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (bytes.includes(0)) throw new Error("Binary artifact: use Download original artifact for the complete file.");
    return {text: new TextDecoder().decode(bytes), range: response.headers.get("Content-Range") || `${bytes.length} bytes`};
}

async function previewArtifact(digest: string, path: string, tail = false) {
    const request = ++artifactRequest;
    artifactSelection = {digest, path, tail};
    previewText = "";
    expectedText = null;
    get("baseline-pane").hidden = true;
    get("preview").hidden = true;
    get<HTMLButtonElement>("preview-compare").disabled = true;
    get("artifact-viewer").hidden = false;
    get("artifact-heading").textContent = path;
    const download = get<HTMLAnchorElement>("preview-download");
    download.href = sourcePrefix + "/v1/artifacts/" + digest;
    download.download = path.split("/").pop() || "artifact";
    get("preview-status").textContent = "Loading saved artifact…";
    try {
        const result = await artifactText(digest, tail);
        if (request !== artifactRequest) return;
        previewText = result.text;
        filterPreview();
        get("preview").hidden = false;
        get<HTMLButtonElement>("preview-compare").disabled = false;
        get("preview-status").textContent = `${tail ? "Last" : "First"} up to 64 KiB · ${result.range}`;
        get("preview").focus();
    } catch (error) {
        if (request === artifactRequest) get("preview-status").textContent = error instanceof Error ? error.message : "Preview unavailable.";
    }
}

async function compareArtifact() {
    const selected = artifactSelection;
    const digest = get<HTMLSelectElement>("compare-artifact").value;
    if (!selected || !digest) return;
    const request = ++artifactRequest;
    get("baseline-pane").hidden = true;
    expectedText = null;
    try {
        const result = await artifactText(digest, selected.tail);
        if (request !== artifactRequest) return;
        expectedText = result.text;
        filterPreview();
        get("baseline-pane").hidden = false;
        get("preview-status").textContent += ` · Comparison range: ${result.range}. Recorded verdict unchanged.`;
    } catch (error) {
        if (request === artifactRequest) get("preview-status").textContent = error instanceof Error ? error.message : "Comparison unavailable.";
    }
}

function browserCredentials(): Record<string, string> {
    const token = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-token"]')?.content;
    const intent = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-intent"]')?.content;
    if (!token || !intent) throw new Error("This page has no editing credentials");
    return {Authorization: "Bearer " + token, "X-CTI-Intent": intent};
}

function renderAnnotation(attempt: Attempt, notes: NoteHistory) {
    const current = notes.current;
    const editable = annotationEnabled && attempt.status === "failed";
    const imported = attempt.category === "known";
    get("annotation").hidden = !editable && !current && !imported;
    annotationEditor.hidden = !editable;
    annotationSelection = editable ? {id: attempt.id, version: current?.version || 0} : null;
    get("annotation-current").textContent = current?.known ? current.comment
        : imported ? "Imported as a known failure." : "No active known-failure mark.";
    markAnnotation.textContent = current?.known ? "Update note" : "Mark known";
    withdrawAnnotation.hidden = !current?.known;
    get("annotation-history").hidden = !notes.recent_edits.length;
    get("annotation-edits").replaceChildren();
    for (const entry of notes.recent_edits) {
        const date = new Date(entry.recorded_at).toLocaleString();
        bullet("annotation-edits", `${entry.known ? "Marked" : "Withdrawn"} by ${entry.author} · ${date} · ${entry.comment}`);
    }
}

async function editAnnotation(action: "mark" | "withdraw") {
    const selection = annotationSelection;
    if (!selection || !annotationEditor.reportValidity()) return;
    const feedback = get("annotation-feedback");
    markAnnotation.disabled = withdrawAnnotation.disabled = true;
    feedback.textContent = "";
    try {
        await api(`/v1/attempts/${selection.id}/annotation`, {
            method: "POST", headers: {...browserCredentials(), "Content-Type": "application/json"},
            body: JSON.stringify({version: selection.version, action, author: annotationAuthor.value,
                                  comment: annotationComment.value}),
        });
        if (annotationSelection !== selection) return;
        annotationComment.value = "";
        await loadDetail(selection.id);
        await loadAttempts();
        feedback.textContent = action === "mark" ? "Saved known-failure note." : "Known-failure mark withdrawn.";
    } catch (error) {
        feedback.textContent = error instanceof Error ? error.message : "Could not update the annotation.";
    } finally {
        markAnnotation.disabled = withdrawAnnotation.disabled = false;
    }
}

function renderEvidence(evidence?: Evidence) {
    const view = get("evidence-context");
    view.replaceChildren();
    view.hidden = !evidence;
    if (!evidence) return;
    if (evidence.harness) addField(view, "Harness", evidence.harness);
    const modes: Record<string, string> = {
        private_session: "Private debugging session", registered_session: "Registered Terminal session",
        provider_replay: "Fresh replay on the execution provider", inspection_only: "Inspection only",
        unavailable: "Capture unavailable",
    };
    addField(view, "Replay capability", modes[evidence.replay]);
    const roles = {sources: "Source inputs", commands: "Commands", environment: "Environment",
                   baseline: "Comparison baseline", dependencies: "Dependencies"};
    for (const [role, label] of Object.entries(roles)) {
        const capture = evidence.context[role];
        if (!capture) continue;
        const names = capture.references.map(reference => reference.name).join(", ");
        addField(view, label, statusLabel(capture.state) + (names ? " · " + names : ""));
    }
}

async function loadDetail(id: string) {
    const request = ++detailRequest;
    resetPreview();
    get("detail").hidden = true;
    launch.disabled = true;
    launchId = "";
    h20ReplaySelection = null;
    nativeRerun = null;
    get("native-rerun").hidden = true;
    rerunForm().reset();
    clearRerunPreview();
    get("native-rerun-status").textContent = "";
    get("h20-replay").hidden = true;
    h20ReplayButton.disabled = true;
    get("h20-replay-result").replaceChildren();
    annotationSelection = null;
    annotationComment.value = "";
    get("annotation-feedback").textContent = "";
    get("launch-result").textContent = "";
    const base = "/v1/attempts/" + id;
    const attempt = await api<Attempt>(base);
    if (request !== detailRequest) return;
    const problems: string[] = [];
    async function optional<T>(path: string, label: string, fallback: T): Promise<T> {
        try {return await api<T>(path);} catch (error) {
            problems.push(label + " unavailable: " + (error instanceof Error ? error.message : "Request failed"));
            return fallback;
        }
    }
    const [artifacts, preservation, phases, baseline, notes, parent, owner, replay] = await Promise.all([
        optional(base + "/artifacts", "Artifact list", {entries: [] as Artifact[]}),
        optional<Preservation>(base + "/preservation", "Preservation", {manifest_state: "unavailable", replay_state: "unavailable",
            missing: [], requirements: [], mounts: [], session_available: false}),
        optional<Page<Phase>>(base + "/phases?limit=100", "Phase list", {items: [], total: 0, next_offset: null}),
        optional<{original: {label: string; sha256: string} | null}>(base + "/baseline", "Baseline", {original: null}),
        optional<NoteHistory>(base + "/annotation", "Annotation history", {current: null, recent_edits: []}),
        optional<Run | null>("/v1/runs/" + attempt.run_id, "Run context", null),
        optional<Campaign | null>("/v1/campaigns/" + attempt.campaign_id, "Campaign context", null),
        attempt.h20_replay ? optional<H20Replay | null>(base + "/h20-replay", "H20 replay check", null) : null,
    ]);
    if (request !== detailRequest) return;
    get("detail").hidden = false;
    get("detail-heading").textContent = attempt.label;
    const triage = get<HTMLAnchorElement>("triage");
    triage.hidden = attempt.status !== "failed";
    triage.href = sourcePrefix + "/triage?attempt=" + id;
    const fields = get("detail-fields");
    fields.replaceChildren();
    addField(fields, "Campaign", owner?.label || attempt.campaign_id);
    addField(fields, "Run", parent?.label || attempt.run_id);
    addField(fields, "Run state", parent?.presentation?.label || parent?.state);
    addField(fields, "Test", attempt.test);
    addField(fields, "Attempt", id);
    addField(fields, "Rerun of attempt", attempt.rerun_of_attempt);
    if (attempt.native_rerun && !sourcePrefix) void openNativeRerun(id, request);
    addField(fields, "Compiler", parent?.compiler);
    addField(fields, "Worker image", parent?.worker_image);
    addField(fields, "Options", parent?.options ? Object.entries(parent.options).map(([key, value]) => `${key}=${value}`).join(" · ") : undefined);
    get("detail-problems").replaceChildren();
    get("detail-problems").hidden = !problems.length;
    for (const problem of problems) bullet("detail-problems", problem);
    renderAnnotation(attempt, notes);
    if (problems.some(problem => problem.startsWith("Annotation history"))) {
        annotationSelection = null;
        annotationEditor.hidden = true;
    }
    addField(fields, "Result tag", attempt.raw_tag);
    if (attempt.failure_signature) addField(fields, "Failure signature", `v${attempt.failure_signature.version} · ${attempt.failure_signature.sha256}`);
    if (attempt.crash) {
        addField(fields, "Crash signal", attempt.crash.signal);
        addField(fields, "Core capture", attempt.crash.artifact || attempt.crash.unavailable?.replaceAll("_", " "));
        addField(fields, "Crash executable", [attempt.crash.compiler.path, attempt.crash.compiler.sha256].filter(Boolean).join(" · "));
    }
    if (attempt.matched_failure_rule) {
        addField(fields, "Matched failure rule", attempt.matched_failure_rule.reason + " · " + attempt.matched_failure_rule.reviewer);
    }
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
    renderEvidence(preservation.evidence);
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
    for (const phase of [...phases.items].sort((a, b) => (a.order ?? 0) - (b.order ?? 0))) {
        const recipe = phase.recipe ? " · " + phase.recipe : "";
        const outcome = phase.outcome && phase.outcome !== "recipe_retained" ? " · " + statusLabel(phase.outcome) : "";
        const elapsed = phase.elapsed_ms === undefined ? "" : " · " + (phase.elapsed_ms / 1000).toFixed(3) + " s elapsed";
        bullet("phases", phase.phase + recipe + outcome + elapsed);
    }
    if (phases.next_offset !== null) bullet("phases", "Additional phases are available from the phase API; this list is limited to 100.");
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
            button.addEventListener("click", () => action(() => previewArtifact(digest, item.path)));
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
    get("standalone-help").textContent = preservation.portable_bundle
        ? "Standalone: download the replay bundle, then run ./tools/cti-session open --bundle /path/to/opencti-session.zip with the pinned runtime."
        : "Standalone: use ./tools/cti-session open --capture /path/to/checksummed-capture if you have a supported retained capture. An inspected bundle alone may not be replayable.";
    const comparisons = get<HTMLSelectElement>("compare-artifact");
    comparisons.replaceChildren(option("", "Choose expected or alternate artifact"));
    const expected = baseline.original?.sha256;
    if (expected) comparisons.add(option(expected, "Original baseline · " + (baseline.original?.label || attempt.baseline_id)));
    for (const entry of artifacts.entries) {
        if (entry.sha256 && entry.sha256 !== expected && !entry.path.endsWith(".tar.gz"))
            comparisons.add(option(entry.sha256, entry.path));
    }
    if (expected) comparisons.value = expected;
    launchId = preservation.session_available ? id : "";
    launch.textContent = preservation.session_kind === "portable" ? "Open debugging session" : "Open in Terminal";
    launch.disabled = !launchId;
    get("launch-result").textContent = "";
    if (attempt.h20_replay) {
        renderH20Replay(replay ?? {ready: false, problems: ["The H20 replay check is unavailable. Reload and try again."]});
        if (replay?.ready) h20ReplaySelection = {attempt: id, ticket: crypto.randomUUID().replaceAll("-", "")};
    }
    get("preview").hidden = true;
    get("detail").scrollIntoView();
}

function renderH20Replay(replay: H20Replay) {
    get("h20-replay").hidden = false;
    h20ReplayButton.disabled = !replay.ready;
    const problems = get("h20-replay-problems");
    problems.replaceChildren();
    problems.hidden = !replay.problems.length;
    for (const problem of replay.problems) bullet("h20-replay-problems", problem);
}

function clearRerunPreview() {
    if (nativeRerun) nativeRerun.review = "";
    rerunSubmit().disabled = true;
    get("native-rerun-preview").hidden = true;
}

async function openNativeRerun(id: string, request: number) {
    const url = "/v1/attempts/" + id + "/native-rerun";
    const preview = await api<NativeRerun>(url).catch(() => null);
    if (request !== detailRequest || !preview) return;
    nativeRerun = {url, ticket: crypto.randomUUID().replaceAll("-", ""), review: ""};
    rerunFlags().value = preview.flags;
    rerunFlags().disabled = !preview.editable;
    input("native-rerun-opt").disabled = !preview.editable;
    get("native-rerun").hidden = false;
}

async function sendNativeRerun(action: "preview" | "submit") {
    const selected = nativeRerun, request = detailRequest;
    if (!selected || (action === "submit" && !selected.review)) return;
    const flags = rerunFlags().value, optimization = input("native-rerun-opt").value;
    const status = get("native-rerun-status");
    const review = selected.review;
    clearRerunPreview();
    status.textContent = action === "preview" ? "Checking recipe…" : "Queuing rerun…";
    try {
        const response = await api<NativeRerun & {id: string}>(selected.url, {
            method: "POST", headers: {...browserCredentials(), "Content-Type": "application/json"},
            body: JSON.stringify({action, optimization, flags, review, request_id: selected.ticket}),
        });
        if (request !== detailRequest) return;
        if (action === "submit") {
            status.replaceChildren("Rerun queued. ", link("View submission", "/run-matrix?submission=" + response.id));
            selected.ticket = crypto.randomUUID().replaceAll("-", "");
        } else if (flags === rerunFlags().value && optimization === input("native-rerun-opt").value) {
            const output = get("native-rerun-preview");
            output.textContent = [response.test, "Image " + response.image, "Master " + (response.baseline || "none"),
                ...response.phases.flatMap(phase => [phase.name, ...phase.argv.map(argv => JSON.stringify(argv))])].join("\n");
            output.hidden = false;
            selected.review = response.review;
            rerunSubmit().disabled = false;
            status.textContent = "Recipe ready for review.";
        } else {
            status.textContent = "Options changed. Preview again.";
        }
    } catch (error) {
        if (request === detailRequest) status.textContent = error instanceof Error ? error.message : "Rerun request failed.";
    }
}

rerunForm().addEventListener("input", clearRerunPreview);
rerunForm().addEventListener("submit", event => { event.preventDefault(); void sendNativeRerun("preview"); });
rerunSubmit().addEventListener("click", () => { void sendNativeRerun("submit"); });

async function submitH20Replay() {
    if (!h20ReplaySelection) return;
    const {attempt, ticket} = h20ReplaySelection, request = detailRequest;
    const url = "/v1/attempts/" + attempt + "/h20-replay";
    const feedback = get("h20-replay-result");
    h20ReplayButton.disabled = true;
    feedback.textContent = "Queuing H20 replay…";
    try {
        const submission = await api<{id: string}>(url, {
            method: "POST", headers: {...browserCredentials(), "Content-Type": "application/json"},
            body: JSON.stringify({request_id: ticket}),
        });
        if (request !== detailRequest) return;
        h20ReplaySelection = null;
        feedback.replaceChildren("H20 replay queued. ", link("View submission", "/run-matrix?submission=" + submission.id));
    } catch (error) {
        if (request !== detailRequest) return;
        feedback.textContent = error instanceof Error ? error.message : "Could not queue the replay.";
        const replay = await api<H20Replay>(url).catch(() => null);
        if (request !== detailRequest) return;
        if (replay) renderH20Replay(replay);
        else h20ReplayButton.disabled = false;
    }
}

async function launchSession() {
    if (!launchId) return;
    const selected = launchId, request = detailRequest;
    launch.disabled = true;
    try {
        const result = await api<{attach_command?: string; terminal_opened?: boolean}>("/v1/attempts/" + selected + "/session", {
            method: "POST", headers: browserCredentials(),
        });
        if (request !== detailRequest) return;
        get("launch-result").textContent = result.terminal_opened ? "Opened debugging session in Terminal."
            : result.attach_command || "Requested Terminal session.";
    } finally {
        if (request === detailRequest) launch.disabled = !launchId;
    }
}

annotationEditor.addEventListener("submit", event => {
    event.preventDefault();
    void editAnnotation("mark");
});
withdrawAnnotation.addEventListener("click", () => void editAnnotation("withdraw"));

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
h20ReplayButton.addEventListener("click", () => action(submitH20Replay));
get("preview-filter").addEventListener("input", filterPreview);
for (const [button, mode] of [["preview-head", "head"], ["preview-tail", "tail"], ["preview-refresh", "refresh"]]) {
    get(button).addEventListener("click", () => {
        const selected = artifactSelection;
        if (selected) void previewArtifact(selected.digest, selected.path, mode === "refresh" ? selected.tail : mode === "tail");
    });
}
get("preview-compare").addEventListener("click", () => void compareArtifact());
action(async () => {
    const runId = dashboardQuery.get("run"), include = dashboardQuery.get("include");
    if (include && Array.from(input("include").options).some(option => option.value === include)) input("include").value = include;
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
