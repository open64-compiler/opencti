import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Attempt = {
    id: string;
    test: string;
    status?: string;
    raw_tag?: string;
    phase_progress: {phase: string; state: string}[];
    session_available: boolean;
};
type Progress = {
    run: {label?: string; state?: string};
    attempts: {items: Attempt[]; offset: number; next_offset: number | null};
    counts: Record<string, number>;
    total: number;
};
type SessionReceipt = {attach_command?: string; terminal_opened?: boolean};

const source = location.pathname.match(/^\/sources\/[1-9][0-9]{0,5}(?=\/run-progress$)/)?.[0] ?? "";
const runId = new URLSearchParams(location.search).get("run") ?? "";
const token = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-token"]')?.content;
const intent = document.querySelector<HTMLMetaElement>('meta[name="cti-browser-intent"]')?.content;
const PAGE_SIZE = 100;
const TERMINAL = new Set(["completed", "incomplete", "failed", "cancelled", "error", "rejected"]);
const STATUS: Record<string, string> = {
    planned: "Queued",
    queued: "Queued",
    running: "Running",
    collecting: "Awaiting collection",
    passed: "Passed",
    failed: "Failed",
    completed: "Completed",
    cancelled: "Cancelled",
    incomplete: "Incomplete",
    interrupted: "Interrupted",
    not_run: "Did not run",
    unverified: "Unverified",
    unobserved: "Unobserved",
    expected_rejection: "Expected rejection",
    unknown: "Unknown",
};

function label(state: string | undefined) {
    if (!state) return STATUS.unknown;
    return Object.hasOwn(STATUS, state) ? STATUS[state] : state.replaceAll("_", " ");
}

function phaseLabel(phase: string) {
    if (phase.startsWith("pgo-")) return "PGO " + phase.slice(4).replaceAll("-", " ");
    return phase[0].toUpperCase() + phase.slice(1).replaceAll("-", " ");
}

async function api<T>(path: string, request?: RequestInit): Promise<T> {
    const response = await fetch(source + path, {cache: "no-store", ...request});
    const body = await response.json();
    if (!response.ok) throw new Error(body.error?.message || "OpenCTI request failed.");
    return body.data;
}

function AttemptRow({attempt}: {attempt: Attempt}) {
    const [opening, setOpening] = useState(false);
    const [receipt, setReceipt] = useState<SessionReceipt | null>(null);
    const [error, setError] = useState("");
    const status = attempt.status ?? "unknown";

    async function openSession() {
        if (!token || !intent) return;
        setOpening(true);
        setError("");
        try {
            setReceipt(await api<SessionReceipt>(`/v1/attempts/${attempt.id}/session`, {
                method: "POST",
                headers: {Authorization: "Bearer " + token, "X-CTI-Intent": intent},
            }));
        } catch (err) {
            setError(err instanceof Error ? err.message : "The debugging session could not be opened.");
        } finally {
            setOpening(false);
        }
    }

    return <tr>
        <th className="progress-test" scope="row">{attempt.test}</th>
        <td>
            <span className="progress-status" data-state={status}>{label(status)}</span>
            {attempt.raw_tag && <span className="progress-tag">{attempt.raw_tag}</span>}
        </td>
        <td>
            {attempt.phase_progress.length > 0 ? <ul className="progress-phases" aria-label="Phase progress">
                {attempt.phase_progress.map(phase => <li key={phase.phase}>
                    <span>{phaseLabel(phase.phase)}</span>
                    <span className="progress-status" data-state={phase.state}>{label(phase.state)}</span>
                </li>)}
            </ul> : <span className="progress-caption">—</span>}
        </td>
        <td>
            <div className="progress-actions">
                {status === "failed" && <a href={source + "/triage?attempt=" + attempt.id}>Triage failure</a>}
                <a href={`${source}/?run=${runId}#attempt-${attempt.id}`}>Attempt details</a>
                {attempt.session_available && token && intent && <button
                    type="button" disabled={opening} onClick={() => void openSession()}>
                    {opening ? "Opening…" : "Open debugging session"}
                </button>}
            </div>
            {(error || receipt) && <div className="progress-session" role="status">
                {error || (receipt?.terminal_opened ? "Opened debugging session in Terminal." : "Debugging session ready.")}
                {receipt?.attach_command && <><br/><code>{receipt.attach_command}</code></>}
            </div>}
        </td>
    </tr>;
}

function RunProgress() {
    const [offset, setOffset] = useState(0);
    const [data, setData] = useState<Progress | null>(null);
    const [error, setError] = useState("");
    const valid = /^[0-9a-f]{64}$/.test(runId);

    useEffect(() => {
        if (!valid) return;
        const controller = new AbortController();
        let timer: ReturnType<typeof setTimeout> | undefined;

        async function refresh() {
            try {
                const result = await api<Progress>(
                    `/v1/runs/${runId}/progress?limit=${PAGE_SIZE}&offset=${offset}`,
                    {signal: controller.signal},
                );
                if (controller.signal.aborted) return;
                setData(result);
                setError("");
                if (TERMINAL.has(result.run.state ?? "")) return;
            } catch (err) {
                if (controller.signal.aborted) return;
                setError(err instanceof Error ? err.message : "The results service could not be reached.");
            }
            timer = setTimeout(() => void refresh(), 1000);
        }

        void refresh();
        return () => {
            controller.abort();
            clearTimeout(timer);
        };
    }, [offset, valid]);

    if (!valid) return <p>Choose a run in the <a href="/run-matrix">Run matrix</a> to view its progress.</p>;
    if (!data) return <p className="progress-notice" role="status">
        {error ? `${error} Retrying…` : "Loading run progress…"}
    </p>;

    const count = (state: string) => data.counts[state] ?? 0;
    const queued = count("planned") + count("queued");
    const finished = count("passed") + count("failed") + count("incomplete") + count("cancelled");
    const currentOffset = data.attempts.offset;
    const changingPage = currentOffset !== offset;
    const nextOffset = data.attempts.next_offset;

    return <>
        <section className="panel progress-summary" aria-labelledby="run-progress-label">
            <div className="progress-actions">
                <h2 id="run-progress-label">{data.run.label || "Selected run"}</h2>
                <a href={`${source}/?run=${runId}`}>Campaign results</a>
            </div>
            <p className="progress-caption" role="status">{label(data.run.state)} · {finished} of {data.total} attempts finished</p>
            {data.total > 0 && <progress className="progress-meter" aria-label="Attempts finished" max={data.total} value={finished}/>}
            <div className="progress-counts">
                <span><strong>{queued}</strong> queued</span>
                <span><strong>{count("running")}</strong> running</span>
                {count("collecting") > 0 && <span><strong>{count("collecting")}</strong> awaiting collection</span>}
                <span><strong>{count("passed")}</strong> passed</span>
                <span><strong>{count("failed")}</strong> failed</span>
                {count("cancelled") > 0 && <span><strong>{count("cancelled")}</strong> cancelled</span>}
                {count("incomplete") > 0 && <span><strong>{count("incomplete")}</strong> incomplete</span>}
            </div>
        </section>
        {error && <p className="notice" role="status">Showing the last saved view. {error} Retrying…</p>}
        <section className="panel" aria-labelledby="progress-attempts">
            <div className="panel-head"><h2 id="progress-attempts">Test attempts</h2></div>
            {data.attempts.items.length ? <div className="table-scroll">
                <table>
                    <thead><tr><th scope="col">Test</th><th scope="col">Status</th><th scope="col">Phases</th><th scope="col">Actions</th></tr></thead>
                    <tbody>{data.attempts.items.map(attempt => <AttemptRow key={attempt.id} attempt={attempt}/>)}</tbody>
                </table>
            </div> : <p className="notice">No attempts have been recorded for this run yet.</p>}
            {data.total > PAGE_SIZE && <nav className="pagination" aria-label="Test attempts pages">
                <button type="button" disabled={changingPage || !currentOffset}
                    onClick={() => setOffset(currentOffset - PAGE_SIZE)}>Previous page</button>
                <span>{currentOffset + 1}–{currentOffset + data.attempts.items.length} of {data.total}</span>
                <button type="button" disabled={changingPage || nextOffset === null}
                    onClick={() => nextOffset !== null && setOffset(nextOffset)}>Next page</button>
            </nav>}
        </section>
    </>;
}

createRoot(document.getElementById("run-progress")!).render(<RunProgress/>);
