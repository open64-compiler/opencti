import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";

type Case = {id: string; test: string; bucket: string; slot: string; type: string; code: string | null; message: string; comment: string; date: string;
             known?: boolean; verified?: boolean; detail?: string; terminal?: string};
type View = {title: string; revision: number; day: string | null; bucket: string | null; back: string;
             daily: Case[]; known: Case[]; buckets: {id: string; options: string; tag: string}[];
             sources: {id: string; title: string}[]};
type Operation =
    {operation: "add"; mode: string; comments: Record<string, string>; pattern: string} |
    {operation: "delete"; mode: string; selected: string[]} |
    {operation: "import"; source: string};
type Review = {review: string; changes: {before: Case | null; after: Case | null}[]; skipped: number};
const weekdays = [["mon", "Monday"], ["tue", "Tuesday"], ["wed", "Wednesday"], ["thu", "Thursday"],
    ["fri", "Friday"], ["sat", "Saturday"], ["sun", "Sunday"]];
const params = new URLSearchParams(location.search);
const schedule = params.get("schedule") ?? "";
// Carry display settings, never a supplied redirect URL or another schedule.
const report = new URLSearchParams(params.get("report") ?? "");
report.delete("schedule");
report.delete("ascii");
for (const field of ["filterin", "filterout"]) {
    if (!report.has(field) && params.has(field)) report.set(field, params.get(field)!);
}
const back = new URLSearchParams(report);
back.set("schedule", schedule);
back.set("known_failures", "1");
const initialScope = Object.fromEntries(["bucket", "day", "filterin", "filterout"]
    .filter(key => params.has(key)).map(key => [key, params.get(key)!]));
const api = "/v1/classic-annotations/" + encodeURIComponent(schedule);
const credentials = {
    Authorization: "Bearer " + document.querySelector<HTMLMetaElement>('meta[name="cti-browser-token"]')?.content,
    "X-CTI-Intent": document.querySelector<HTMLMetaElement>('meta[name="cti-browser-intent"]')?.content ?? "",
    "Content-Type": "application/json",
};

async function request<T>(url: string, body?: object, signal?: AbortSignal): Promise<T> {
    const response = await fetch(url, {cache: "no-store", signal, ...(body && {
        method: "POST", headers: credentials, body: JSON.stringify(body),
    })});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message || "The annotation request failed.");
    return result.data;
}

function CaseName({item}: {item: Case}) {
    return <>
        <strong>{item.test}</strong>
        <small>{item.bucket}{item.slot && " · " + item.slot}</small>
        <small title={item.type}>{item.code ?? item.type}{item.known && " · Known"}</small>
        {item.verified === false && <small>Refresh Classic export to edit this failure.</small>}
        {(item.detail || item.terminal) && <div className="annotation-case-links">
            {item.detail && <a href={item.detail}>Details</a>}
            {item.terminal && <a href={item.terminal}>Open in Terminal</a>}
        </div>}
        {item.message && <details><summary>Diagnostic</summary><p>{item.message}</p></details>}
    </>;
}

function ReviewPanel({plan, action, applying, apply, close}: {
    plan: Review; action: Operation; applying: boolean; apply: () => void; close: () => void;
}) {
    const panel = useRef<HTMLElement>(null);
    useEffect(() => panel.current?.focus(), []);
    return <section ref={panel} tabIndex={-1} className="panel annotation-review" aria-labelledby="annotation-review">
        <div className="panel-head"><h2 id="annotation-review">Review changes</h2>
            <span>{plan.changes.length} annotation changes</span></div>
        {action.operation === "import" && <p className="notice">
            Import replaces the destination list. Unmatched source annotations skipped: {plan.skipped}.
        </p>}
        {plan.changes.length > 0 && <div className="table-scroll"><table>
            <thead><tr><th>Test and bucket</th><th>Current annotation</th><th>After applying</th></tr></thead>
            <tbody>{plan.changes.map(({before, after}) => {
                const entry = (after ?? before)!;
                return <tr key={entry.id}><td><strong>{entry.test}</strong><br/>{entry.bucket}{entry.slot && " · " + entry.slot}</td>
                    <td>{before ? [before.code ?? before.type, before.comment, before.date].filter(Boolean).join(" · ") : "—"}</td>
                    <td>{after ? [after.code ?? after.type, after.comment, after.date].filter(Boolean).join(" · ") : "Removed"}</td>
                </tr>;
            })}</tbody>
        </table></div>}
        <div className="annotation-actions">
            <button type="button" onClick={apply} disabled={applying || !plan.changes.length}>
                {action.operation === "import" ? "Replace destination annotations" : "Apply changes"}
            </button>
            <button type="button" onClick={close} disabled={applying}>Close review</button>
        </div>
    </section>;
}

function Editor() {
    const [scope, setScope] = useState(initialScope);
    const [draftScope, setDraftScope] = useState(initialScope);
    const [tab, setTab] = useState(params.get("mode") === "import" ? "import" : "edit");
    const [data, setData] = useState<View | null>(null);
    const [source, setSource] = useState("");
    const [reload, setReload] = useState(0);
    const [comments, setComments] = useState<Record<string, string>>({});
    const [daySelected, setDaySelected] = useState<Record<string, boolean>>({});
    const [deleteSelected, setDeleteSelected] = useState<Record<string, boolean>>({});
    const [shared, setShared] = useState("");
    const [pattern, setPattern] = useState("");
    const [addMode, setAddMode] = useState("selected");
    const [deleteMode, setDeleteMode] = useState("selected");
    const [search, setSearch] = useState("");
    const [review, setReview] = useState<{plan: Review; action: Operation} | null>(null);
    const [busy, setBusy] = useState(false);
    const [status, setStatus] = useState("");
    const [error, setError] = useState("");
    const query = "?" + new URLSearchParams(scope);
    const bulk = data?.bucket == null;
    useEffect(() => {
        if (!schedule) return;
        const controller = new AbortController();
        request<View>(api + query, undefined, controller.signal).then(view => {
            if (controller.signal.aborted) return;
            setData(view);
            setSource(previous => view.sources.some(item => item.id === previous) ? previous : view.sources[0]?.id ?? "");
        }).catch(err => {
            if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Could not load annotations.");
        });
        return () => controller.abort();
    }, [query, reload]);
    useEffect(() => {
        if (schedule) history.replaceState(null, "", "?" + new URLSearchParams({schedule, ...scope, mode: tab,
            ...(report.size ? {report: report.toString()} : {})}));
    }, [scope, tab]);

    function reset() {
        setReview(null);
        setComments({});
        setDaySelected({});
        setDeleteSelected({});
        setShared("");
        setPattern("");
        setAddMode("selected");
        setDeleteMode("selected");
    }

    async function preview(action: Operation) {
        setBusy(true);
        setReview(null);
        setError("");
        setStatus("");
        try {
            const plan = await request<Review>(api + "/preview" + query, action);
            setReview({plan, action});
        } catch (err) {
            setError(err instanceof Error ? err.message : "Could not preview changes.");
        } finally {
            setBusy(false);
        }
    }

    async function apply() {
        if (!review) return;
        setBusy(true);
        setError("");
        try {
            const result = await request<{changed: number; revision: number}>(api + "/apply" + query,
                {...review.action, review: review.plan.review});
            reset();
            setStatus(`Saved ${result.changed} annotation changes. Revision ${result.revision}.`);
            setReload(previous => previous + 1);
        } catch (err) {
            setReview(null);
            setError(err instanceof Error ? err.message : "Could not apply changes.");
        } finally {
            setBusy(false);
        }
    }

    if (!schedule) return <p className="notice">Open an editor link from the Classic failures page for a registered schedule.</p>;
    if (!data) return <p className="notice" role="status">{error || "Loading Classic annotations…"}
        {error && <> <a href={"/classic-failures?" + back}>Back to failures</a></>}</p>;
    const selectedDay = bulk
        ? Object.fromEntries(Object.keys(daySelected).filter(id => daySelected[id]).map(id => [id, shared]))
        : Object.fromEntries(Object.entries(comments).filter(([, comment]) => comment.trim()));
    const selectedKnown = Object.keys(deleteSelected).filter(id => deleteSelected[id]);
    const show = (item: Case) => !search || [item.test, item.bucket, item.code, item.comment]
        .some(value => value?.toLowerCase().includes(search.trim().toLowerCase()));
    return <>
        <div className="panel">
            <div className="panel-head"><div><h2>{data.title}</h2><span>Annotation revision {data.revision}</span></div>
                <a href={report.size ? "/classic-failures?" + back : data.back}>Back to failures</a></div>
            <div className="annotation-actions">
                <button type="button" aria-pressed={tab === "edit"} disabled={busy} onClick={() => {setTab("edit"); setReview(null);}}>Edit annotations</button>
                <button type="button" aria-pressed={tab === "import"} disabled={busy} onClick={() => {setTab("import"); setReview(null);}}>Import from schedule</button>
            </div>
            {tab === "edit" && <form className="filters annotation-scope" onSubmit={event => {
                event.preventDefault();
                reset();
                setData(null);
                setError("");
                setScope(Object.fromEntries(Object.entries(draftScope).filter(([, value]) => value)));
                setReload(previous => previous + 1);
            }}>
                <label className="field" htmlFor="annotation-bucket">Bucket<select id="annotation-bucket" aria-label="Bucket" value={draftScope.bucket ?? ""} onChange={event =>
                    setDraftScope({...draftScope, bucket: event.target.value})}>
                    <option value="">All buckets</option>
                    {data.buckets.map(item => <option key={item.id} value={item.id}>{item.options} / {item.tag}</option>)}
                </select></label>
                <label className="field" htmlFor="annotation-day">Reference day<select id="annotation-day" aria-label="Reference day" value={draftScope.day ?? ""} onChange={event =>
                    setDraftScope({...draftScope, day: event.target.value})}>
                    <option value="">Saved annotations only</option>
                    {weekdays.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select></label>
                <label className="field">Include failure codes<input value={draftScope.filterin ?? ""} onChange={event =>
                    setDraftScope({...draftScope, filterin: event.target.value})}/></label>
                <label className="field">Exclude failure codes<input value={draftScope.filterout ?? ""} onChange={event =>
                    setDraftScope({...draftScope, filterout: event.target.value})}/></label>
                <button type="submit" disabled={busy}>Load scope</button>
                <label className="field">Find a test<input type="search" value={search} onChange={event => setSearch(event.target.value)}/></label>
            </form>}
        </div>
        {error && <p className="notice" role="alert">{error}</p>}
        {status && <p className="notice" role="status">{status}</p>}
        {tab === "import" ? <section className="panel annotation-panel">
            <div className="panel-head"><h2>Import known failures</h2></div>
            {data.sources.length ? <div className="annotation-actions">
                <label htmlFor="annotation-source">Source schedule<select id="annotation-source" aria-label="Source schedule" value={source} disabled={busy} onChange={event => {setSource(event.target.value); setReview(null);}}>
                    {data.sources.map(item => <option key={item.id} value={item.id}>{item.title} ({item.id})</option>)}</select></label>
                <button type="button" disabled={busy || !source} onClick={() => void preview({operation: "import", source})}>Preview import</button>
            </div> : <p className="annotation-empty">Register another editable Classic schedule to import its annotations.</p>}
        </section> : <div className="annotation-layout">
            <section className="panel annotation-panel" aria-labelledby="known-list">
                <div className="panel-head"><h2 id="known-list">Saved annotations</h2><span>{data.known.length}</span></div>
                {data.known.length ? <div className="table-scroll"><table><thead><tr><th>Test</th><th>Comment</th><th>Remove</th></tr></thead>
                    <tbody>{data.known.filter(show).map(item => <tr key={item.id}><td><CaseName item={item}/></td>
                        <td>{item.comment || "—"}{item.date && <small>{item.date}</small>}</td>
                        <td><input type="checkbox" aria-label={"Remove " + item.test + " from " + item.bucket}
                            checked={Boolean(deleteSelected[item.id])} onChange={event =>
                                setDeleteSelected({...deleteSelected, [item.id]: event.target.checked})}/></td>
                    </tr>)}</tbody></table></div> : <p className="annotation-empty">No annotations in this scope.</p>}
                <div className="annotation-actions">
                    {!bulk && <label htmlFor="annotation-delete-mode">Delete mode<select id="annotation-delete-mode" aria-label="Delete mode" value={deleteMode} onChange={event => setDeleteMode(event.target.value)}>
                        <option value="selected">Selected tests</option><option value="same_message">Same diagnostic</option>
                        <option value="same_comment">Same comment</option></select></label>}
                    <button type="button" disabled={busy || !selectedKnown.length}
                        onClick={() => void preview({operation: "delete", mode: deleteMode, selected: selectedKnown})}>Preview delete</button>
                </div>
            </section>
            <section className="panel annotation-panel" aria-labelledby="day-list">
                <div className="panel-head"><h2 id="day-list">Reference failures</h2><span>{data.daily.length}</span></div>
                {data.daily.length ? <div className="table-scroll"><table><thead><tr><th>Test</th><th>{bulk ? "Add" : "Comment"}</th></tr></thead>
                    <tbody>{data.daily.filter(show).map(item => <tr key={item.id}><td><CaseName item={item}/></td>
                        <td>{bulk ? <input type="checkbox" aria-label={"Add " + item.test + " from " + item.bucket}
                            disabled={!item.verified} checked={Boolean(daySelected[item.id])} onChange={event => setDaySelected({...daySelected, [item.id]: event.target.checked})}/>
                            : <input type="text" disabled={!item.verified} maxLength={500} aria-label={"Comment for " + item.test} value={comments[item.id] ?? ""}
                                onChange={event => setComments({...comments, [item.id]: event.target.value})}/>}</td>
                    </tr>)}</tbody></table></div> : <p className="annotation-empty">{data.day ? "No failures in this scope." : "Select a reference day to add annotations."}</p>}
                <div className="annotation-actions">
                    {bulk ? <label>Shared comment<input maxLength={500} value={shared} onChange={event => setShared(event.target.value)}/></label>
                        : <label htmlFor="annotation-add-mode">Add mode<select id="annotation-add-mode" aria-label="Add mode" value={addMode} onChange={event => setAddMode(event.target.value)}>
                            <option value="selected">Commented tests</option><option value="same_message">Same diagnostic</option>
                            <option value="pattern">Diagnostic pattern</option></select></label>}
                    {addMode === "pattern" && <label>Diagnostic pattern<input maxLength={256} value={pattern}
                        onChange={event => setPattern(event.target.value)} placeholder="Python regular expression"/></label>}
                    <button type="button" disabled={busy || !Object.keys(selectedDay).length}
                        onClick={() => void preview({operation: "add", mode: addMode, comments: selectedDay, pattern: addMode === "pattern" ? pattern : ""})}>Preview add</button>
                </div>
            </section>
        </div>}
        {review && <ReviewPanel plan={review.plan} action={review.action} applying={busy}
            apply={() => void apply()} close={() => setReview(null)}/>}
    </>;
}

createRoot(document.getElementById("classic-known-failures")!).render(<Editor/>);
