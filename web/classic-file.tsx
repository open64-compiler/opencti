import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Artifact = {
    name: string; role: string; download: string; tail_limited: boolean;
    metadata: {mode: string; size: number; modified: string} | null;
    preview: {head: string; tail: string; binary: boolean; truncated: boolean};
    links: {options?: string; tmout?: string};
    tests: {test: string; result: string; detail?: string; terminal?: string}[];
    test_count: number;
};

const query = new URLSearchParams(window.location.search);
const schedule = query.get("schedule") ?? "";
const key = query.get("file") ?? "";
const valid = /^[a-zA-Z0-9_-]{1,64}$/.test(schedule) && /^[0-9a-f]{64}$/.test(key);
const roles: Record<string, string> = {
    log: "Live summary log", options: "Options file", tmout: "Test Manager output", rerun: "Rerun log",
    schedule: "Registered schedule", triage: "Triage log", "daily-cache": "Failure cache snapshot", "known-cache": "Known-failure snapshot",
};

function App() {
    const [data, setData] = useState<Artifact | null>(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [find, setFind] = useState("");
    const [lines, setLines] = useState("300");
    const [includes, setIncludes] = useState(false);
    const [request, setRequest] = useState({find: "", lines: "300", includes: "0", refresh: 0});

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
                setData(null);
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
                    {data.links.options && <a href={data.links.options}>Options file</a>}
                    {data.links.tmout && <a href={data.links.tmout}>TM output</a>}
                    <a href={data.download} download>Download original</a>
                </nav>
            </div>
            {!data.preview.binary && <form className="panel-head" onSubmit={event => {
                event.preventDefault();
                setRequest({find, lines, includes: includes ? "1" : "0", refresh: request.refresh + 1});
            }}>
                <label className="field">Find lines<input type="search" value={find} maxLength={256}
                    onChange={event => setFind(event.target.value)}/></label>
                <label className="field" htmlFor="classic-lines">Show</label>
                <select id="classic-lines" value={lines} onChange={event => setLines(event.target.value)}>
                    <option value="100">Last 100 matching lines</option>
                    <option value="300">Last 300 matching lines</option>
                    <option value="1000">Last 1,000 matching lines</option>
                    <option value="all">All matching lines</option>
                </select>
                {data.role === "options" && <label>
                    <input type="checkbox" checked={includes} onChange={event => setIncludes(event.target.checked)}/>
                    Expand literal includes
                </label>}
                <button type="submit" disabled={busy}>Refresh preview</button>
            </form>}
            <div className="classic-file-body">
                {data.metadata && <small>{data.metadata.mode} · {data.metadata.size} bytes · Modified{" "}
                    <time dateTime={data.metadata.modified}>{new Date(data.metadata.modified).toLocaleString()}</time></small>}
                {data.preview.binary ? <p>Binary file. Download the original to inspect its bytes.</p>
                    : <><pre>{data.preview.head || "(no lines)"}</pre>
                        {data.preview.truncated && <><p>Preview shortened. Download the original for the complete file.</p>
                            <pre>{data.preview.tail}</pre></>}
                        {data.tail_limited && <small>Showing the selected tail of this file.</small>}</>}
            </div>
        </section>}
        {data && data.tests.length > 0 && <section className="panel classic-file">
            <div className="panel-head"><h2>Failures in this log</h2>
                {data.test_count > data.tests.length && <small>Showing {data.tests.length} of {data.test_count}. See the failure matrix for more.</small>}
            </div>
            <div className="classic-file-body">
                <ul>{data.tests.map(item => <li key={item.test}>
                    <strong>{item.test}</strong> · {item.result}
                    {item.detail && <> · <a href={item.detail}>Details</a></>}
                    {item.terminal && <> · <a href={item.terminal}>Open in Terminal</a></>}
                </li>)}</ul>
            </div>
        </section>}
    </>;
}
createRoot(document.getElementById("classic-file")!).render(<App/>);
