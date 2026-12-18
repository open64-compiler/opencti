import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Artifact = {
    name: string; role: string; download: string; tail_limited: boolean;
    metadata: {mode: string; size: number; modified: string} | null;
    preview: {head: string; tail: string; binary: boolean; truncated: boolean};
    links: {options?: string; tmout?: string; rerun?: string; remaster?: string; harness?: string; report?: string};
    tests: {test: string; result: string; detail?: string; saved?: string; terminal?: string; passed?: boolean; diagnostic?: string;
            rerun_review?: string; promotion_review?: string}[];
    test_count: number; page: number; page_size: number;
};

const query = new URLSearchParams(window.location.search);
const schedule = query.get("schedule") ?? "";
const key = query.get("file") ?? "";
const valid = /^[a-zA-Z0-9_-]{1,64}$/.test(schedule) && /^[0-9a-f]{64}$/.test(key);
const roles: Record<string, string> = {
    file: "Registered file", report: "Build report", harness: "Harness output",
    log: "Live summary log", options: "Options file", tmout: "Test Manager output", rerun: "Rerun log",
    schedule: "Registered schedule", triage: "Triage log", "daily-cache": "Failure cache snapshot", "known-cache": "Known-failure snapshot",
};

function Events({text, select}: {text: string; select: (id: string) => void}) {
    const nodes: React.ReactNode[] = [];
    let start = 0;
    for (const match of text.matchAll(/(?:Adding|Launching|Completed|New group)( [0-9]+:)/g)) {
        const end = match.index! + match[0].length;
        nodes.push(text.slice(start, end - match[1].length),
            <button key={end} className="event-filter" onClick={() => select(match[1])}>{match[1]}</button>);
        start = end;
        if (nodes.length >= 2000) break;
    }
    return <pre>{nodes}{text.slice(start)}</pre>;
}

type SavedCase = {
    changes: {file: string; days: number}[];
    artifacts: {name: string; status: string; download: string | null}[];
};

function SavedFiles({url}: {url: string}) {
    const [open, setOpen] = useState(false);
    const [saved, setSaved] = useState<SavedCase | null>(null);
    const [error, setError] = useState(false);
    useEffect(() => {
        if (!open) return;
        const controller = new AbortController();
        setError(false);
        void fetch(url, {signal: controller.signal, cache: "no-store"}).then(async response => {
            if (!response.ok) throw new Error();
            const packet = await response.json();
            if (!controller.signal.aborted) setSaved(packet.data);
        }).catch(() => {if (!controller.signal.aborted) setError(true);});
        return () => controller.abort();
    }, [open, url]);
    return <details onToggle={event => setOpen(event.currentTarget.open)}>
        <summary>Saved files and changes</summary>
        {error ? <p>Saved files are unavailable.</p> : saved ? <>
            {saved.changes.map((item, i) => <p key={i}>{item.file} changed {item.days} days before capture.</p>)}
            <ul>{saved.artifacts.map((item, i) => <li key={i}>
                {item.download ? <a href={item.download} download>{item.name}</a> : item.name + " · " + item.status}
            </li>)}</ul>
        </> : <p>Loading…</p>}
    </details>;
}

function App() {
    const [data, setData] = useState<Artifact | null>(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const initialFind = (query.get("find") ?? "").slice(0, 256);
    const limit = query.get("lines") ?? "300";
    const initialLines = /^(all|[0-9]{1,7})$/.test(limit) ? limit : "300";
    const [find, setFind] = useState(initialFind);
    const [lines, setLines] = useState(initialLines);
    const [includes, setIncludes] = useState(false);
    const [basic, setBasic] = useState(false);
    const [interval, setIntervalSeconds] = useState("0");
    const [request, setRequest] = useState({find: initialFind, lines: initialLines, includes: "0", mode: "literal", page: "0", refresh: 0});

    function selectEvent(id: string) {
        setFind(id);
        setLines("all");
        setBasic(false);
        setRequest({...request, find: id, mode: "literal", lines: "all", page: "0"});
    }

    useEffect(() => {
        if (!data || busy || error || !Number(interval)) return;
        const timer = window.setTimeout(() => setRequest(old => ({...old, refresh: old.refresh + 1})), Number(interval) * 1000);
        return () => window.clearTimeout(timer);
    }, [interval, data, busy, error, request]);

    useEffect(() => {
        if (!valid) return;
        const controller = new AbortController();
        setBusy(true);
        setError("");
        const {refresh, ...options} = request;
        const endpoint = `/v1/classic-files/${encodeURIComponent(schedule)}/${key}?${new URLSearchParams(options)}`;
        void fetch(endpoint, {signal: controller.signal, cache: "no-store"}).then(async response => {
            const packet = await response.json();
            if (!response.ok) throw new Error(packet.error?.message || "The artifact could not be read.");
            if (!controller.signal.aborted) setData(packet.data);
        }).catch(err => {
            if (!controller.signal.aborted) {
                setError(err instanceof Error ? err.message : "The artifact could not be read.");
            }
        }).finally(() => {if (!controller.signal.aborted) setBusy(false);});
        return () => controller.abort();
    }, [request]);

    if (!valid) return <p className="notice">Open a registered artifact from Classic schedules or Classic failures.</p>;
    return <>
        <h1 className="classic-detail-title">{data?.name ?? "Classic artifact"}</h1>
        {error && <p role="alert" className="notice">{error}</p>}
        {busy && !data && <p role="status" className="notice">Loading artifact…</p>}
        {data && <section className="panel classic-file">
            <div className="panel-head">
                <h2>{roles[data.role]}</h2>
                <nav className="classic-detail-links" aria-label="Artifact actions">
                    <a href={"/classic-schedule?" + new URLSearchParams({schedule})}>Back to schedule</a>
                    <a href={"/classic-failures?" + new URLSearchParams({schedule})}>Back to failures</a>
                    {data.links.harness && <a href={data.links.harness}>Harness output</a>}
                    {data.links.report && <a href={data.links.report}>Build report</a>}
                    {data.role === "options" && <a href="/registries#options">Option reference</a>}
                    {data.links.options && <a href={data.links.options}>Options file</a>}
                    {data.links.tmout && <a href={data.links.tmout}>TM output</a>}
                    {data.links.rerun && <a href={data.links.rerun}>Classic rerun form</a>}
                    {data.links.remaster && <a href={data.links.remaster}>Classic remaster form</a>}
                    <a href={data.download} download>Download original</a>
                </nav>
            </div>
            {!data.preview.binary && <form className="panel-head" onSubmit={event => {
                event.preventDefault();
                setRequest({find, lines, mode: basic ? "basic" : "literal", page: "0", includes: includes ? "1" : "0", refresh: request.refresh + 1});
            }}>
                <label className="field">Find lines<input type="search" value={find} maxLength={256}
                    onChange={event => setFind(event.target.value)}/></label>
                <label><input type="checkbox" checked={basic} onChange={event => setBasic(event.target.checked)}/>
                    Basic regular expression</label>
                <label className="field">Matching lines
                    <input value={lines} pattern="all|[0-9]{1,7}" required title="Last N lines or all" list="tails"
                        onChange={event => setLines(event.target.value)}/>
                    <datalist id="tails"><option value="100"/><option value="300"/><option value="1000"/><option value="all"/></datalist>
                    <small>Enter a count for the tail, or all</small>
                </label>
                <label className="field">Refresh every
                    <select value={interval} onChange={event => setIntervalSeconds(event.target.value)}>
                        <option value="0">Off</option><option value="5">5 seconds</option><option value="30">30 seconds</option>
                        <option value="60">1 minute</option><option value="300">5 minutes</option>
                    </select>
                </label>
                {data.role === "options" && <label>
                    <input type="checkbox" checked={includes} onChange={event => setIncludes(event.target.checked)}/>
                    Expand literal includes
                </label>}
                <button disabled={busy} type="button" onClick={() => selectEvent("")}>Clear filter</button>
                <button type="submit" disabled={busy}>Refresh preview</button>
            </form>}
            <div className="classic-file-body" hidden={!!error}>
                {data.metadata && <small>{data.metadata.mode} · {data.metadata.size} bytes · Modified{" "}
                    <time dateTime={data.metadata.modified}>{new Date(data.metadata.modified).toLocaleString()}</time></small>}
                {data.preview.binary ? <p>Binary file. Download the original to inspect its bytes.</p>
                    : <><Events text={data.preview.head || "(no lines)"} select={selectEvent}/>
                        {data.preview.truncated && <><p>Preview shortened. Download the original for the complete file.</p>
                            <Events text={data.preview.tail} select={selectEvent}/></>}
                        {data.tail_limited && <small>Showing the selected tail of this file.</small>}</>}
            </div>
        </section>}
        {data && !error && data.test_count > data.page_size && <nav className="panel-head" aria-label="Log results">
            <button disabled={busy || data.page === 0} onClick={() => setRequest({...request, page: String(data.page - 1)})}>Previous cases</button>
            <span>Page {data.page + 1} of {Math.ceil(data.test_count / data.page_size)} · {data.test_count} cases</span>
            <button disabled={busy || (data.page + 1) * data.page_size >= data.test_count}
                onClick={() => setRequest({...request, page: String(data.page + 1)})}>Next cases</button>
        </nav>}
        {data && !error && [false, true].map(passed => {
            const cases = data.tests.filter(item => !!item.passed === passed);
            return cases.length > 0 && <section className="panel classic-file" key={String(passed)}>
                <div className="panel-head"><h2>{passed ? "Passes" : "Failures"} in this log</h2>
                    <a href="/registries#results">Result reference</a>
                </div>
                <div className="classic-file-body">
                    <ul>{cases.map((item, i) => <li key={i}>
                        <strong>{item.test}</strong> · {item.result}
                        {item.detail ? <> · <a href={item.detail}>Details</a></> : !passed && " · No saved details"}
                        {item.rerun_review && <> · <a href={item.rerun_review}>Review native rerun</a></>}
                        {item.promotion_review && <> · <a href={item.promotion_review}>Review baseline promotion</a></>}
                        {item.terminal && <> · <a href={item.terminal}>Open in Terminal</a></>}
                        {item.diagnostic && <p className="classic-diagnostic">{item.diagnostic}</p>}
                        {item.saved && <SavedFiles key={item.saved} url={item.saved}/>}
                    </li>)}</ul>
                </div>
            </section>;
        })}
    </>;
}
createRoot(document.getElementById("classic-file")!).render(<App/>);
