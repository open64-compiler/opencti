import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Failure = {
    run_id: string; test: string; phase: string; tag: string; command: string;
    compiler: string; revision: string; repository: string; image: string;
    expected: string | null; actual: string | null; expected_name: string; actual_name: string;
    first_difference: number | null; first_column: number | null; comparison_basis: string;
    preview_line: number; preview_column: number;
    diagnostic: string; truncated: boolean; command_truncated: boolean; logs: {name: string; sha256: string}[];
    terminal_available: boolean; replay_available: boolean; replay_problem: string; missing: string[];
};
type Replay = {
    session_id: string; outcome: "passed" | "failed" | "timeout" | "error"; diagnostic_match: boolean | null;
    failure_phase: string | null; phases: {name: string; exit_code: number; output: string; truncated: boolean}[];
};
type Terminal = {terminal_opened?: boolean; attach_command?: string};
const source = location.pathname.match(/^\/sources\/[1-9][0-9]{0,5}(?=\/triage$)/)?.[0] ?? "";
const attempt = new URLSearchParams(location.search).get("attempt") ?? "";
const token = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-token"]')?.content;
const intent = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-intent"]')?.content;

async function request<T>(action: "triage" | "triage-replay" | "session"): Promise<T> {
    if (!/^[0-9a-f]{64}$/.test(attempt)) throw new Error("Open Triage from a failed test in Run progress.");
    const init: RequestInit = {cache: "no-store"};
    if (action !== "triage") {
        if (!token || !intent) throw new Error("This dashboard is read-only.");
        init.method = "POST";
        init.headers = {Authorization: "Bearer " + token, "X-CTI-Intent": intent, "Content-Type": "application/json"};
        if (action === "triage-replay") init.body = "{}";
    }
    const response = await fetch(source + "/v1/attempts/" + attempt + "/" + action, init);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error?.message || "The dashboard could not complete the request.");
    return body.data;
}

function Copy({value, name}: {value: string; name: string}) {
    const [label, setLabel] = useState("Copy");
    return <button className="copy" aria-label={"Copy " + name} onClick={async () => {
        try {
            await navigator.clipboard.writeText(value);
            setLabel("Copied");
        } catch {
            setLabel("Select and copy manually");
        }
        window.setTimeout(() => setLabel("Copy"), 2500);
    }}>{label}</button>;
}

function Output({kind, data}: {kind: "Expected" | "Actual"; data: Failure}) {
    const {first_difference: line, first_column: column, preview_line: first = 1, preview_column: offset = 1} = data;
    const value = kind === "Expected" ? data.expected : data.actual;
    const name = kind === "Expected" ? data.expected_name : data.actual_name;
    const lines = value?.split("\n") ?? [];
    const focus = (line ?? first) - first;
    const start = Math.max(0, focus - 3);
    const end = Math.min(lines.length, focus + 5);
    return <section className="output" aria-label={kind}>
        <h3>{kind}</h3>
        <code className="path">{name || "File name unavailable"}</code>
        {value === null ? <p>No saved text preview. Check the full logs.</p> :
            lines.slice(start, end).map((row, i) => {
                const index = start + i;
                const selected = index === focus && line !== null && column !== null;
                const chars = Array.from(row);
                const at = (column ?? 1) - (index === 0 ? offset : 1);
                const left = selected ? Math.max(0, at - 48) : 0;
                const right = selected ? at + 80 : 128;
                const char = chars[at] ?? (index + 1 < lines.length ? "\n" : "");
                const visible = ({"\n": "↵ newline", "\r": "CR", "\t": "⇥ tab", " ": "␣ space",
                    "": "end of file"} as Record<string, string>)[char] ?? char;
                if (!selected && !row && index === lines.length - 1 && index > 0) return null;
                return <div className={"code-line" + (selected ? " changed" : "")} key={index}>
                    <span>{first + index}</span>
                    <code>
                        {(left > 0 || (index === 0 && offset > 1)) && "…"}
                        {selected ? <>{chars.slice(left, at).join("")}<mark>{visible}</mark>
                            {chars.slice(at + 1, right).join("")}</> :
                            value === "" ? "(empty file)" : chars.slice(0, right).join("")}
                        {chars.length > right && "…"}
                    </code>
                </div>;
            })}
        {end < lines.length && <p>More lines in the full log</p>}
    </section>;
}

function Summary({data}: {data: Failure}) {
    const comparison = Boolean(data.expected_name || data.actual_name);
    const {first_difference: line, first_column: column} = data;
    return <div className="panel summary">
        {comparison && <>
            <div className="panel-head"><h2>Output comparison</h2>
                {line && <strong>First difference · line {line}, column {column}</strong>}</div>
            {data.comparison_basis && <code className="basis">{data.comparison_basis}</code>}
            <div className="pair">
                <Output kind="Expected" data={data}/>
                <Output kind="Actual" data={data}/>
            </div>
            {!line && data.expected !== null && data.actual !== null &&
                <p className="notice">No difference visible in this preview. Inspect the full files and comparison log.</p>}
        </>}
        {comparison && line && data.diagnostic && <details className="diagnostic">
            <summary>Comparison log</summary><pre>{data.diagnostic}</pre>
        </details>}
        {(!comparison || (!line && data.diagnostic)) && <section className="diagnostic">
            <h2>{data.phase === "compile" ? "Compiler diagnostic" : comparison ? "Comparison log" : "Failure log"}</h2>
            {data.diagnostic ? <pre>{data.diagnostic}</pre> :
                <p>No diagnostic text was recorded here. Check the logs and saved artifacts in Attempt details.</p>}
        </section>}
        {data.truncated && <p className="notice">Preview shortened. Use the full logs and artifacts for complete evidence.</p>}
    </div>;
}

function Receipt({result, number}: {result: Replay; number: number}) {
    const summary = {
        passed: "Saved commands completed through the original failing step",
        timeout: "Timed out during " + result.failure_phase,
        error: "Could not complete " + result.failure_phase,
        failed: "Failed during " + result.failure_phase,
    }[result.outcome];
    return <details className="receipt">
        <summary>Replay {number} · {summary}
            {result.diagnostic_match === true && " · Diagnostic matches the original"}
            {result.diagnostic_match === false && " · Diagnostic differs from the original"}</summary>
        <p>Temporary workspace <code>{result.session_id.slice(0, 12)}</code> removed</p>
        {result.phases.map(phase => <section key={phase.name}>
            <h3>{phase.name} · exit {phase.exit_code}{phase.truncated && " · last output only"}</h3>
            {phase.output && <pre>{phase.output}</pre>}
        </section>)}
    </details>;
}

function Actions({data}: {data: Failure}) {
    const [busy, setBusy] = useState("");
    const [error, setError] = useState("");
    const [results, setResults] = useState<Replay[]>([]);
    const [terminal, setTerminal] = useState<Terminal | null>(null);
    const replay = Boolean(token && intent && data.replay_available);
    const shell = Boolean(token && intent && data.terminal_available);
    async function start(action: "triage-replay" | "session") {
        setError("");
        setBusy(action);
        try {
            if (action === "session") setTerminal(await request<Terminal>(action));
            else {
                const result = await request<Replay>(action);
                setResults(current => [...current, result]);
            }
        } catch (e) {
            setError(e instanceof Error ? e.message : "Could not start a private workspace.");
        } finally {
            setBusy("");
        }
    }
    return <section className="panel workspace" aria-label="Debugging">
        <div className="action-row">
            <button className="primary" disabled={!replay || !!busy} onClick={() => void start("triage-replay")}>
                {busy === "triage-replay" ? "Replaying saved commands…" : "Replay in a fresh workspace"}
            </button>
            <button disabled={!shell || !!busy} onClick={() => void start("session")}>
                {busy === "session" ? "Opening session…" : "Open in Terminal"}
            </button>
            {replay && <span>Each replay uses a private copy. The original stays unchanged.</span>}
        </div>
        {!replay && <p className="reason"><b>{shell ? "Manual debugging available" : "Inspection only"}</b>
            {" · "}{data.replay_problem || "Replay is disabled on this dashboard."}
            {data.missing.length > 0 && <> Missing evidence includes {data.missing.slice(0, 10).join(", ")}.</>}</p>}
        {error && <p className="problem" role="alert">{error}</p>}
        <div aria-live="polite">
            {terminal && <div className="attach"><strong>{terminal.terminal_opened ? "Opened in Terminal." :
                terminal.attach_command ? "Private session ready. Run this command in Terminal." : "Terminal session requested."}</strong>
                {terminal.attach_command && <><Copy name="attach command" value={terminal.attach_command}/>
                    <pre>{terminal.attach_command}</pre></>}
            </div>}
            {results.map((result, index) => <Receipt key={result.session_id} result={result} number={index + 1}/>)}
        </div>
    </section>;
}

function Triage({data}: {data: Failure}) {
    const details = source + "/?run=" + data.run_id + "#attempt-" + attempt;
    const reason = new Map([
        ["DiffPgmOut", "Output mismatch"], ["CompileErr", "Compile error"], ["LinkErr", "Link error"],
        ["ExecErr", "Runtime error"], ["CompilerCrash", "Compiler crash"], ["DiagnosticMismatch", "Diagnostic mismatch"],
    ]).get(data.tag);
    return <>
        <nav aria-label="Attempt navigation" className="trail">
            <a href={source + "/run-progress?run=" + data.run_id}>Run progress</a>
            <span aria-hidden="true">/</span><a href={details}>Attempt details</a><span aria-hidden="true">/</span>
            <span aria-current="page">Failure triage</span>
        </nav>
        <div className="title">
            <h1>{data.test}</h1>
            <strong className="verdict">{reason || data.tag || "Failed"}</strong>
        </div>
        <Actions data={data}/>
        <div className="layout">
            <div>
                <Summary data={data}/>
                <section className="panel command">
                    <div className="panel-head"><h2>Failing command</h2>
                        {data.command_truncated ? <span>Command shortened</span> : data.command && <Copy name="failing command" value={data.command}/>}</div>
                    {data.command ? <pre>{data.command}</pre> : <p className="notice">Command not recorded</p>}
                </section>
            </div>
            <aside>
                <section className="panel facts">
                    <h2>Failure context</h2>
                    <dl>
                        <dt>Failing step</dt>
                        <dd>{data.phase || "Not recorded"}{data.phase === "run" && data.tag === "DiffPgmOut" && " · output comparison"}</dd>
                        {reason && <><dt>Result code</dt><dd><code>{data.tag}</code></dd></>}
                        <dt>Compiler</dt><dd>{data.compiler || "Version not recorded"}</dd>
                        <dt>Source revision</dt>
                        <dd>{data.repository && <span>{data.repository} · </span>}
                            {data.revision ? <><code>{data.revision.slice(0, 12)}</code>
                                <Copy name="source revision" value={data.revision}/></> : "Not recorded"}</dd>
                    </dl>
                    {data.image && <details><summary>Worker image</summary><code>{data.image}</code></details>}
                </section>
                <section className="panel logs">
                    <h2>Full logs and files</h2>
                    {data.logs.length > 0 && <ul>{data.logs.map(log => <li key={log.name}>
                        <a href={source + "/v1/artifacts/" + log.sha256} target="_blank" rel="noopener noreferrer">{log.name}</a>
                    </li>)}</ul>}
                    <a href={details}>View all saved artifacts</a>
                </section>
            </aside>
        </div>
    </>;
}

function App() {
    const [data, setData] = useState<Failure>();
    const [error, setError] = useState("");
    useEffect(() => {
        request<Failure>("triage").then(failure => {
            document.title = failure.test + " · Failure triage · OpenCTI";
            setData(failure);
        }).catch(e => setError(e.message));
    }, []);
    if (error) return <p className="problem" role="alert">{error} <a href="/run-matrix">Return to Run matrix</a></p>;
    return data ? <Triage data={data}/> : <p role="status">Reading saved evidence…</p>;
}

createRoot(document.getElementById("triage")!).render(<App/>);
