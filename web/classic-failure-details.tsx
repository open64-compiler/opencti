import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {adoptionRequest, ChangeDiff, labels, plans, PromotionProvenance} from "./adoption-review";
import type {Review, State} from "./adoption-review";

type Artifact = {name: string; role: string; status: string; size: number; preview: string | null; download: string | null};
type CaseDetails = {test: string; type: string; diagnostic: string; log: string; log_sha256: string;
                    view: string; work_dir: string; options: string; host: string; cores: string[];
                    core_limit: boolean; notice: string; artifacts: Artifact[]; classic: string | null; terminal: string | null;
                    current_log: boolean; classic_log: string | null; native_log: string | null; back: string;
                    rerun: {href: string | null; error: string | null} | null; baseline_promotion: boolean};
type Preview = {binary: boolean; truncated: boolean; head: string; tail: string};
const query = new URLSearchParams(location.search);
const schedule = query.get("schedule") ?? "";
const identifier = query.get("case") ?? "";
const valid = /^[a-zA-Z0-9_-]{1,64}$/.test(schedule) && /^[0-9a-f]{64}$/.test(identifier);
const groups = [
    ["Run records", ["summary", "options"]],
    ["Working files", ["working"]],
    ["Source and master files", ["source"]],
] as const;
const unavailable: Record<string, string> = {
    missing: "Missing at capture",
    outside_roots: "Outside the configured capture roots",
    unreadable: "Unreadable at capture",
    too_large: "Exceeded the 16 MiB capture limit",
};

async function request<T>(url: string, signal: AbortSignal): Promise<T> {
    const response = await fetch(url, {cache: "no-store", signal});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message || "This Classic artifact is unavailable.");
    return result.data;
}

function hashTarget() {
    try {
        return decodeURIComponent(location.hash.slice(1));
    } catch {
        return "";
    }
}

function ArtifactPanel({item, id, open, toggle}: {item: Artifact; id: string; open: boolean; toggle: () => void}) {
    const [data, setData] = useState<Preview | null>(null);
    const [error, setError] = useState("");
    useEffect(() => {
        if (!open || !item.preview) return;
        const controller = new AbortController();
        setError("");
        setData(null);
        request<Preview>(item.preview, controller.signal).then(value => {
            if (!controller.signal.aborted) setData(value);
        }).catch(err => {
            if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Could not read the artifact.");
        });
        return () => controller.abort();
    }, [open, item.preview]);
    return <section className="panel classic-file" id={id} aria-label={item.name}>
        <div className="panel-head"><div>
            <h3>{item.name}</h3>
            {item.status === "saved" ? <span>{item.size.toLocaleString()} bytes</span> : <span>{unavailable[item.status]}</span>}
        </div>
            {item.download && <div className="classic-detail-links">
                <button type="button" onClick={toggle} aria-expanded={open} aria-controls={id + "-preview"}>{open ? "Hide preview" : "Show preview"}</button>
                <a href={item.download} download>Download</a>
            </div>}
        </div>
        {open && item.preview && <div className="classic-file-body" id={id + "-preview"}>
            {error ? <p role="alert">{error}</p> : data ? data.binary
                ? <p>Binary file. Download to inspect the saved bytes.</p>
                : <><pre>{data.head || (data.truncated ? "" : "(empty file)")}</pre>
                    {data.truncated && <><p>Preview shortened. Download the full file.</p><pre>{data.tail}</pre></>}
                </> : <p role="status">Loading preview…</p>}
        </div>}
    </section>;
}

function BaselinePromotion() {
    const [opened, setOpened] = useState(false);
    const [reviewer, setReviewer] = useState("");
    const [reason, setReason] = useState("");
    const [review, setReview] = useState<Review>();
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const draftChanged = Boolean(review?.promotion &&
        (reviewer.trim() !== review.promotion.reviewer || reason.trim() !== review.promotion.reason));

    async function preview() {
        setBusy(true);
        setError("");
        setReview(undefined);
        try {
            const path = `/v1/classic-details/${encodeURIComponent(schedule)}/${identifier}/baseline-promotion`;
            setReview(await adoptionRequest<Review>(path, {reviewer, reason}));
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            setBusy(false);
        }
    }

    async function stage(current: Review) {
        setBusy(true);
        setError("");
        try {
            const result = await adoptionRequest<{state: State}>(`${plans}/${current.id}/apply`);
            setReview({...current, state: result.state});
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            setBusy(false);
        }
    }

    return <section className="panel classic-file classic-promotion" aria-label="Baseline promotion">
        <div className="panel-head">
            <button type="button" aria-expanded={opened} aria-controls="promotion-body" onClick={() => setOpened(!opened)}>
                Review baseline promotion
            </button>
        </div>
        {opened && <div className="classic-file-body" id="promotion-body">
            <form onSubmit={event => {event.preventDefault(); void preview();}}>
                <label className="field">Reviewer
                    <input required maxLength={100} value={reviewer} disabled={busy} onChange={event => setReviewer(event.target.value)}/>
                </label>
                <label className="field">Reason
                    <input required maxLength={500} value={reason} disabled={busy} onChange={event => setReason(event.target.value)}/>
                </label>
                <button type="submit" disabled={busy}>Preview promotion</button>
            </form>
            {busy && <p role="status">Working…</p>}
            {error && <p role="alert">{error}</p>}
            {review?.promotion && <>
                <dl className="classic-metadata">
                    <dt>Status</dt><dd role="status">{labels[review.state]}</dd>
                    <dt>Git revision</dt><dd><code>{review.base_revision}</code></dd>
                    <PromotionProvenance promotion={review.promotion}/>
                </dl>
                {review.changes.map(change => <ChangeDiff key={change.path} change={change}/>)}
                <p>Staging creates a baseline generation for future plans. The saved failure keeps its original master.</p>
                {draftChanged && <p role="status">Preview the updated reviewer or reason before staging.</p>}
                <div className="classic-detail-links">
                    {(review.state === "prepared" || review.state === "staging") && <button type="button" disabled={busy || draftChanged}
                        onClick={() => void stage(review)}>Stage baseline generation</button>}
                    <a href={`/test-adoption#${review.id}`}>Open saved generation review</a>
                </div>
            </>}
        </div>}
    </section>;
}

function Details({data}: {data: CaseDetails}) {
    const seen = new Set<string>();
    const files = data.artifacts.map((item, index) => {
        let anchor = item.name;
        while (seen.has(anchor)) anchor = `file-${index}-${anchor}`;
        seen.add(anchor);
        return {item, anchor};
    });
    const [opened, setOpened] = useState<Record<string, boolean>>({});
    useEffect(() => {
        function navigate() {
            const target = hashTarget();
            const section = document.getElementById(target);
            if (!section) return;
            section.scrollIntoView({block: "start"});
            setOpened(previous => ({...previous, [target]: true}));
        }
        navigate();
        window.addEventListener("hashchange", navigate);
        return () => window.removeEventListener("hashchange", navigate);
    }, []);
    return <>
        <h1 className="classic-detail-title">{data.test}</h1>
        <section className="panel classic-detail-meta" aria-labelledby="failure-summary">
            <div className="panel-head"><div><h2 id="failure-summary">Saved Classic failure</h2><span>{data.type}</span></div></div>
            <nav className="classic-detail-links" aria-label="Failure actions">
                <a href={data.back}>Back to failures</a>
                {data.terminal && <a href={data.terminal}>Open in Terminal</a>}
                {data.rerun?.href && <a href={data.rerun.href}>Review linked native rerun</a>}
                {data.classic && <a href={data.classic}>Open Classic details</a>}
                {data.native_log ? <a href={data.native_log}>Open run log</a>
                    : data.classic_log && <a href={data.classic_log}>Open Classic run log</a>}
            </nav>
            {!data.current_log && <p className="notice">The original log slot has changed or is unavailable. This page shows the saved copy.</p>}
            {data.rerun?.error && <p className="notice">Rerun unavailable. {data.rerun.error}</p>}
            {data.notice && <p className="notice">{data.notice}</p>}
            <dl className="classic-metadata">
                <dt>Log file</dt><dd>{data.log}</dd>
                <dt>Work directory</dt><dd>{data.work_dir || "Unavailable"}</dd>
                <dt>Options file</dt><dd>{data.options || "Unavailable"}</dd>
                <dt>View</dt><dd>{data.view || "Unavailable"}</dd>
                <dt>Host</dt><dd>{data.host || "Unavailable"}</dd>
                <dt>Core files</dt><dd>{data.cores.length > 0
                    ? <ul className="classic-core-list">{data.cores.map(path => <li key={path}>{path}</li>)}</ul>
                    : "None found in the captured work directory"}{data.core_limit && <small> (listing limited)</small>}</dd>
                {data.diagnostic && <><dt>Diagnostic</dt><dd className="classic-diagnostic">{data.diagnostic}</dd></>}
            </dl>
            <nav className="classic-files" aria-label="Saved files">
                {groups.map(([label, roles]) => {
                    const found = files.filter(({item}) => (roles as readonly string[]).includes(item.role));
                    return <div key={label}><h3>{label}</h3>
                        {found.length ? <ul>{found.map(({item, anchor}) => <li key={anchor}>
                            <a href={"#" + encodeURIComponent(anchor)} onClick={() =>
                                setOpened(previous => ({...previous, [anchor]: true}))}>{item.name}</a>
                            {item.status !== "saved" && <small> · {unavailable[item.status]}</small>}
                        </li>)}</ul> : <span>None found</span>}
                    </div>;
                })}
            </nav>
        </section>
        {data.baseline_promotion && <BaselinePromotion/>}
        {files.map(({item, anchor}) => <ArtifactPanel key={anchor} id={anchor} item={item}
            open={Boolean(opened[anchor])} toggle={() => setOpened({...opened, [anchor]: !opened[anchor]})}/>)}
    </>;
}

function App() {
    const [data, setData] = useState<CaseDetails | null>(null);
    const [error, setError] = useState("");
    useEffect(() => {
        if (!valid) return;
        const controller = new AbortController();
        request<CaseDetails>(`/v1/classic-details/${encodeURIComponent(schedule)}/${identifier}`, controller.signal)
            .then(value => {if (!controller.signal.aborted) setData(value);})
            .catch(err => {if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Could not load the saved failure.");});
        return () => controller.abort();
    }, []);
    if (!valid || error) return <><h1>Classic failure details</h1>
        <p className="notice" role="status">{error || "Open a captured case from the Classic failures view."}</p></>;
    return data ? <Details data={data}/> : <p className="notice" role="status">Loading saved failure…</p>;
}

createRoot(document.getElementById("classic-failure-details")!).render(<App/>);
