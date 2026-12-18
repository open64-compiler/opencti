import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {BaselinePromotionReview} from "./classic-promotion";
import {adoptionRequest} from "./adoption-review";

const booleans = {
    known_failures: "Known failures column",
    only_known_failures: "Known failures only",
    old_log: "Include older logs",
    show_setup: "Setup links",
    show_version: "Compiler versions",
    show_rerun: "Rerun logs",
    suppress_no_fails: "Hide buckets with no matching failures",
    cellcolor: "Schedule colors",
    full_known_failures: "Full known-failure text",
};
const textFields = {
    filterin: "Include failure codes",
    filterout: "Exclude failure codes",
    bucketin: "Include buckets",
    bucketout: "Exclude buckets",
    sortresby: "Failure sort",
};
const statuses: Record<string, string> = {
    passed: "Passed", failed: "Failures", running: "Running", setup: "Setup", outdated: "Old log", unavailable: "Unavailable",
};

type Filters = Record<string, string | boolean | number>;
type Failure = {test: string; type: string; code: string | null; message: string; comment: string; date: string;
                known?: boolean; regression?: boolean; marked_unknown?: boolean; detail?: string | null; terminal?: string | null};
type Cell = {status: string; stale: boolean; failures: Failure[]; visible_total: number; unknown_count: number; known_count: number; passed: number;
             total: number; stamp: string; log: string | null; update: string | null; reruns: {label: string; href: string | null}[]};
type Data = {
    title: string; refresh_revision?: string;
    columns: {day: string; label: string; version: string; cache: string | null; refresh: string | null; can_refresh?: boolean}[];
    rows: {id: number; options: string; tag: string; keywords: string[]; option_href: string | null; color_class: string;
           known: Failure[]; known_total: number; known_update: string | null; cells: (Cell | null)[]}[];
    filters: Filters; filtered: number; suppressed: number; links: Record<string, string | null>; as_of: string;
};
type Entry = {id: string; title: string; baseline_promotions?: boolean};
type SavedRun = {id: string; label: string; cases: {id: string; test: string}[]};
const initial = new URLSearchParams(location.search);
const promotionLink = location.hash === "#baseline-promotions";
const fields = [...Object.keys(booleans), ...Object.keys(textFields), "bucketsort", "limit"];
const initialFilters = Object.fromEntries(fields.filter(key => initial.has(key)).map(key => [key, initial.get(key)!]));

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
    const response = await fetch(path, {signal, cache: "no-store"});
    const body = await response.json();
    if (!response.ok) throw new Error(body.error?.message || "Classic failures are unavailable.");
    return body.data;
}

function Action({href, children}: {href?: string | null; children: React.ReactNode}) {
    return href ? <a href={href}>{children}</a> : null;
}

function FailureList({failures, knownColumn = false, full = false}: {failures: Failure[]; knownColumn?: boolean; full?: boolean}) {
    return <ul className="classic-failure-list">{failures.map((failure, index) => <li key={index}>
        <div className="classic-test-name" title={failure.message ? failure.test + " — " + failure.message : failure.test}>
            <strong>{knownColumn && !full ? failure.test.slice(-40) : failure.test}</strong>
        </div>
        <div className="classic-failure-meta">
            {[failure.code, failure.known && "Known", failure.marked_unknown && "Unknown",
                failure.regression && "Regression"].filter(Boolean).join(" · ")}
        </div>
        {knownColumn && failure.comment && <small title={failure.comment}>
            {full ? failure.comment : failure.comment.slice(0, 25)}{failure.date && " (" + failure.date + ")"}
        </small>}
        <div className="classic-failure-links">
            <Action href={failure.detail}>Details</Action>
            <Action href={failure.terminal}>Open in Terminal</Action>
        </div>
    </li>)}</ul>;
}

type FailureGroup = {code: string; comment: string; count: number};
type KnownGroups = {overall: FailureGroup[]; options: {name: string; groups: FailureGroup[]}[]};

function GroupedFailures({endpoint}: {endpoint: string}) {
    const [open, setOpen] = useState(false);
    const [scope, setScope] = useState("");
    const [groups, setGroups] = useState<KnownGroups | null>(null);
    const [error, setError] = useState("");
    useEffect(() => {
        if (!open) return;
        const controller = new AbortController();
        setError("");
        setGroups(null);
        setScope("");
        get<KnownGroups>(endpoint, controller.signal).then(result => {
            if (!controller.signal.aborted) setGroups(result);
        }).catch(failure => {
            if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "Groups unavailable.");
        });
        return () => controller.abort();
    }, [endpoint, open]);
    const rows = scope ? groups?.options.find(item => item.name === scope)?.groups ?? [] : groups?.overall ?? [];
    const report = new URL(endpoint, location.origin);
    report.searchParams.set("ascii", "1");
    return <details className="classic-known-groups" onToggle={event => setOpen(event.currentTarget.open)}>
        <summary>Group known failures</summary>
        {open && (error ? <p role="alert">{error}</p> : groups ? <>
            <label>Options file <select value={scope} onChange={event => setScope(event.target.value)}>
                <option value="">All options files</option>
                {groups.options.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}
            </select></label>
            <a href={report.pathname + report.search} download="known-failure-groups.txt">Download all groups by options file</a>
            {rows.length > 0 ? <div className="table-scroll"><table>
                <thead><tr><th>Occurrences</th><th>Failure code</th><th>Comment</th></tr></thead>
                <tbody>{rows.map(row => <tr key={row.code + "\0" + row.comment}>
                    <td>{row.count}</td><td>{row.code}</td><td>{row.comment}</td>
                </tr>)}</tbody>
            </table></div> : <p>No matching annotations with comments.</p>}
        </> : <p role="status">Loading grouped failures…</p>)}
    </details>;
}

function Matrix({data, ascii, grouped, endpoint, reload}: {
    data: Data; ascii: string; grouped: string; endpoint: string; reload: () => void;
}) {
    const {filters} = data;
    const [busy, setBusy] = useState("");
    const [notice, setNotice] = useState("");
    const [error, setError] = useState("");
    const requestedDay = initial.get("refresh");
    const force = Boolean(filters.old_log);
    async function update(day: string) {
        setBusy(day);
        setNotice("");
        setError("");
        try {
            const result = await adoptionRequest<{logs_with_evidence: number; failure_rows: number}>(endpoint + "/refresh",
                {day, force, revision: data.refresh_revision});
            setNotice(day.toUpperCase() + " refreshed · " + result.logs_with_evidence + " logs · " + result.failure_rows + " failures");
            reload();
        } catch (err) {
            setError((err as Error).message);
        } finally {
            setBusy("");
        }
    }
    return <section className="panel" aria-labelledby="classic-failure-title">
        <div className="panel-head"><div>
            <h2 id="classic-failure-title">{data.title}</h2>
            <span>{data.rows.length} buckets displayed{data.filtered > 0 && ` · ${data.filtered} filtered`}
                {data.suppressed > 0 && ` · ${data.suppressed} hidden`}</span>
        </div><time dateTime={data.as_of}>{data.as_of.replace("T", " ")}</time></div>
        <nav className="schedule-links" aria-label="Failure workflows">
            <Action href={data.links.schedule}>Show schedule</Action>
            <Action href={data.links.classic}>Classic failure page</Action>
            <Action href={data.links.known_edit}>Edit known failures</Action>
            <Action href={data.links.known_import}>Import known failures</Action>
            <Action href={data.links.registry}>Failure codes</Action>
            <a href={ascii} download="known-failures.txt">Download known failures</a>
        </nav>
        {data.refresh_revision && <div className="classic-refresh">
            {error ? <p role="alert">{error}</p> : <p role="status">{busy ? "Refreshing " + busy.toUpperCase() + "…" :
                notice || (requestedDay && data.columns.some(c => c.day === requestedDay && c.can_refresh)
                    ? "Select Refresh for " + requestedDay.toUpperCase() + " to update that day."
                    : "Refresh reads the scheduled logs for one day into a private copy.")}</p>}
            {force && <small>Older logs are included. Refresh will ignore the log date.</small>}
        </div>}
        <GroupedFailures endpoint={grouped}/>
        <div className="table-scroll">
            <table className="schedule-table classic-failure-table">
                <thead><tr><th scope="col">Options file / view</th>
                    {filters.known_failures && <th scope="col">Known failures
                        <div className="classic-failure-links"><Action href={data.links.known_cache}>Cache</Action></div>
                    </th>}
                    {data.columns.map(column => <th scope="col" key={column.day}>
                        <span>{column.label}</span><small>Unknown / known / passed / total</small>
                        {column.version && <small>{column.version}</small>}
                        <div className="classic-failure-links">
                            <Action href={column.cache}>Cache</Action><Action href={column.refresh}>Refresh Classic cache</Action>
                            {column.can_refresh && <button type="button" disabled={!!busy}
                                onClick={() => void update(column.day)}>
                                {force ? "Refresh including older logs" : "Refresh"} · {column.day.toUpperCase()}
                            </button>}
                        </div>
                    </th>)}
                </tr></thead>
                <tbody>{data.rows.map(row => <tr key={row.id} className={filters.cellcolor ? row.color_class : undefined}>
                    <th scope="row">{row.option_href ? <a href={row.option_href}>{row.options}</a> : row.options}
                        <small>{row.tag}</small>{row.keywords.length > 0 && <small>{row.keywords.join(", ")}</small>}
                    </th>
                    {filters.known_failures && <td data-day="known_failures">
                        <FailureList failures={row.known} knownColumn full={Boolean(filters.full_known_failures)}/>
                        {row.known_total > row.known.length && <small>{row.known.length} of {row.known_total}</small>}
                        <Action href={row.known_update}>Edit known</Action>
                    </td>}
                    {row.cells.map((cell, index) => <td key={index} data-day={data.columns[index].day}>{cell && <>
                        {cell.stale && <small className="stale-failure-cache">Cached failures differ from the current log.</small>}
                        <FailureList failures={cell.failures}/>
                        {cell.visible_total > cell.failures.length && <small>{cell.failures.length} of {cell.visible_total}</small>}
                        <div className="schedule-state" data-state={cell.status}>
                            {cell.status === "setup" && !filters.show_setup ? null : statuses[cell.status] ?? cell.status}
                        </div>
                        {cell.status !== "outdated" && <div className="classic-failure-counts">
                            {[cell.unknown_count, cell.known_count, cell.passed, cell.total].join(" / ")}
                        </div>}
                        {cell.stamp && <small>{cell.stamp}</small>}
                        <div className="classic-failure-links">
                            <Action href={cell.log}>Run log</Action><Action href={cell.update}>Edit known</Action>
                            {cell.reruns.map(item => <Action key={item.label} href={item.href}>{item.label}</Action>)}
                        </div>
                    </>}</td>)}
                </tr>)}</tbody>
            </table>
            {!data.rows.length && <p className="notice">No buckets match these filters.</p>}
        </div>
    </section>;
}

function BatchPromotion({schedule, initialCase, initialOpen}: {schedule: string; initialCase: string; initialOpen: boolean}) {
    const [open, setOpen] = useState(initialOpen);
    const [runs, setRuns] = useState<SavedRun[]>();
    const [selectedRun, setSelectedRun] = useState("");
    const [checked, setChecked] = useState<string[]>([]);
    const [error, setError] = useState("");
    const endpoint = `/v1/classic-details/${encodeURIComponent(schedule)}/baseline-promotions`;
    useEffect(() => {
        if (!open || runs) return;
        const controller = new AbortController();
        setError("");
        get<{runs: SavedRun[]}>(endpoint, controller.signal).then(({runs: choices}) => {
            if (controller.signal.aborted) return;
            const preferred = choices.find(run => run.cases.some(item => item.id === initialCase));
            setSelectedRun(preferred?.id ?? choices[0]?.id ?? "");
            if (preferred) setChecked([initialCase]);
            setRuns(choices);
        }).catch(problem => {
            if (!controller.signal.aborted) setError(problem.message);
        });
        return () => controller.abort();
    }, [endpoint, initialCase, open, runs]);
    const run = runs?.find(item => item.id === selectedRun);
    return <section className="panel classic-promotion classic-promotion-batch" id="baseline-promotions"
                    aria-label="Multiple baseline promotion">
        <div className="panel-head">
            <button type="button" aria-expanded={open} aria-controls="batch-promotion-body" onClick={() => setOpen(!open)}>
                Review baseline promotions
            </button>
        </div>
        {open && <div className="batch-promotion-body" id="batch-promotion-body">
            {error ? <p role="alert">{error}</p> : !runs ? <p role="status">Loading linked failures…</p> :
                !run ? <p>No saved run has two linked comparison failures.</p> : <>
                    <label className="field">Saved run
                        <select value={selectedRun} onChange={event => {
                            setSelectedRun(event.target.value);
                            setChecked([]);
                        }}>
                            {runs.map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
                        </select>
                    </label>
                    <fieldset>
                        <legend>Linked failures</legend>
                        <p>Select 2–32 failures from this saved run. Preview verifies their saved evidence and Git masters.</p>
                        <ul>{run.cases.map(item => <li key={item.id}>
                            <label>
                                <input type="checkbox" checked={checked.includes(item.id)}
                                    disabled={checked.length >= 32 && !checked.includes(item.id)}
                                    onChange={event => setChecked(event.target.checked ? [...checked, item.id]
                                        : checked.filter(identifier => identifier !== item.id))}/>
                                {item.test}
                            </label>
                            <a href={`/classic-failure-details?${new URLSearchParams({schedule, case: item.id})}`}>Details</a>
                        </li>)}</ul>
                        <p role="status">{checked.length} selected</p>
                    </fieldset>
                    <BaselinePromotionReview key={run.id} endpoint={endpoint} cases={checked}/>
                </>}
        </div>}
    </section>;
}

function ClassicFailures() {
    const [entries, setEntries] = useState<Entry[]>([]);
    const [selected, setSelected] = useState("");
    const [query, setQuery] = useState(initialFilters);
    const [draft, setDraft] = useState(initialFilters);
    const [data, setData] = useState<Data | null>(null);
    const [error, setError] = useState("");
    useEffect(() => {
        const controller = new AbortController();
        get<{schedules: Entry[]}>("/v1/classic-failures", controller.signal).then(({schedules}) => {
            if (controller.signal.aborted) return;
            setEntries(schedules);
            const match = schedules.find(entry => entry.id === initial.get("schedule"));
            if (initial.has("schedule") && !match) setError("This failure report is not registered. Choose a schedule.");
            else setSelected(match?.id ?? schedules[0]?.id ?? "");
        }).catch(err => {
            if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Classic failure list unavailable.");
        });
        return () => controller.abort();
    }, []);
    const endpoint = "/v1/classic-failures/" + encodeURIComponent(selected);
    const [generation, setGeneration] = useState(0);
    useEffect(() => {
        if (!selected) return;
        const controller = new AbortController();
        const params = new URLSearchParams(query);
        const page = new URLSearchParams({schedule: selected, ...query});
        if (promotionLink && selected === initial.get("schedule") && initial.has("promotion"))
            page.set("promotion", initial.get("promotion")!);
        history.replaceState(null, "", "?" + page + (page.has("promotion") ? "#baseline-promotions" : ""));
        let timer: ReturnType<typeof setTimeout> | undefined;
        async function refresh() {
            try {
                const result = await get<Data>(endpoint + "?" + params, controller.signal);
                if (!controller.signal.aborted) {
                    setData(result);
                    setError("");
                }
            } catch (err) {
                if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Classic failures unavailable.");
            }
            if (!controller.signal.aborted) timer = setTimeout(() => void refresh(), 5000);
        }
        void refresh();
        return () => {
            controller.abort();
            clearTimeout(timer);
        };
    }, [endpoint, selected, query, generation]);
    const value = (key: string) => String(draft[key] ?? data?.filters[key] ?? "");
    const checked = (key: string) => draft[key] === undefined ? Boolean(data?.filters[key]) : draft[key] === "1";
    return <>
        <form onSubmit={event => {event.preventDefault(); setQuery({...draft});}}>
            <div className="filters classic-failure-controls">
                <div className="field"><label htmlFor="failure-schedule">Schedule</label>
                    <select id="failure-schedule" value={selected} onChange={event => {
                        setSelected(event.target.value);
                        setQuery({});
                        setDraft({});
                        setData(null);
                    }}>
                        {!selected && <option value="">Choose a schedule</option>}
                        {entries.map(entry => <option key={entry.id} value={entry.id}>{entry.title}</option>)}
                    </select>
                </div>
                {Object.entries(textFields).map(([key, label]) => <label className="field" key={key}>{label}
                    <input value={value(key)} onChange={event => setDraft({...draft, [key]: event.target.value})}
                           placeholder={key === "sortresby" ? "ALPHABETIC or codes" : "Comma-separated"}/>
                </label>)}
                <label className="field">Bucket order<select value={value("bucketsort") || "default"}
                    onChange={event => setDraft({...draft, bucketsort: event.target.value})}>
                    <option value="default">Schedule order</option><option value="options">Options file</option>
                    <option value="view">View</option>
                </select></label>
                <label className="field">Display limit<input type="number" min="1" max="1000" value={value("limit") || "12"}
                    onChange={event => setDraft({...draft, limit: event.target.value})}/></label>
                <button type="submit" disabled={!selected}>Apply filters</button>
            </div>
            {data && <fieldset className="failure-display-options"><legend>Display</legend>
                {Object.entries(booleans).map(([key, label]) => <label key={key}>
                    <input type="checkbox" checked={checked(key)}
                           onChange={event => setDraft({...draft, [key]: event.target.checked ? "1" : "0"})}/> {label}
                </label>)}
            </fieldset>}
        </form>
        {error && <p role="status" className="notice">{error}</p>}
        {entries.find(entry => entry.id === selected)?.baseline_promotions &&
            <BatchPromotion key={"promotion:" + selected} schedule={selected}
                initialCase={selected === initial.get("schedule") ? initial.get("promotion") ?? "" : ""}
                initialOpen={promotionLink && selected === initial.get("schedule")}/>}
        {data && !error ? <Matrix key={"matrix:" + selected} data={data} endpoint={endpoint} reload={() => setGeneration(value => value + 1)}
            ascii={endpoint + "?" + new URLSearchParams({...query, ascii: "1"})}
            grouped={endpoint + "/groups?" + new URLSearchParams(query)}/>
            : !error && <p role="status" className="notice">Loading Classic failures…</p>}
    </>;
}

createRoot(document.getElementById("classic-failures")!).render(<ClassicFailures/>);
