import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Job = {ticket: string; state: string; variant?: string; case?: string; tag?: string | null};
type Listing = {jobs: Job[]; total: number};

const jobsUrl = "/v1/dtm-pilot/jobs";
const cancellable = new Set(["queued", "running", "submission_uncertain"]);
const meta = (name: string) => document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`)?.content ?? "";
const label = (state: string) => state.replaceAll("_", " ");

async function request<T>(url: string, signal?: AbortSignal, cancel = false): Promise<T> {
    const response = await fetch(url, {
        cache: "no-store",
        signal,
        ...(cancel && {
            method: "POST",
            headers: {
                Authorization: "Bearer " + meta("cti-browser-token"),
                "X-CTI-Intent": meta("cti-browser-intent"),
                "Content-Type": "application/json",
            },
            body: "{}",
        }),
    });
    const envelope = await response.json();
    if (!response.ok) throw new Error(envelope.error?.message ?? "The request failed.");
    return envelope.data;
}

function Pilot() {
    const [listing, setListing] = useState<Listing>();
    const [refreshError, setRefreshError] = useState("");
    const [actionError, setActionError] = useState("");
    const [confirmation, setConfirmation] = useState("");
    const [pending, setPending] = useState("");

    useEffect(() => {
        if (pending) return;
        const controller = new AbortController();
        let timer: number;
        async function refresh() {
            try {
                const data = await request<Listing>(jobsUrl, controller.signal);
                if (!controller.signal.aborted) {
                    setListing(data);
                    setRefreshError("");
                }
            } catch (error) {
                if (!controller.signal.aborted) setRefreshError(String(error));
            }
            if (!controller.signal.aborted) timer = window.setTimeout(refresh, 2000);
        }
        void refresh();
        return () => {
            controller.abort();
            window.clearTimeout(timer);
        };
    }, [pending]);

    async function cancel(ticket: string) {
        setPending(ticket);
        setActionError("");
        setConfirmation("");
        try {
            const updated = await request<Job>(`${jobsUrl}/${ticket}/cancel`, undefined, true);
            setListing(current => current && {...current, jobs: current.jobs.map(job => job.ticket === ticket ? updated : job)});
        } catch (error) {
            setActionError(String(error));
        } finally {
            setPending("");
        }
    }

    return <>
        {refreshError && <p className="notice" role="alert">{refreshError} Displayed status may be stale.</p>}
        {actionError && <p className="notice" role="alert">{actionError}</p>}
        {!listing && !refreshError && <p role="status">Loading pilot attempts…</p>}
        {listing && (listing.jobs.length === 0
            ? <p className="notice">No tickets have been submitted to this pilot.</p>
            : <section className="panel" aria-label="Pilot attempts">
                {listing.total > listing.jobs.length && <p className="notice">
                    Showing {listing.jobs.length} of {listing.total} tickets.
                </p>}
                <div className="table-scroll"><table>
                    <thead><tr><th>Test</th><th>Ticket</th><th>Status</th><th>Action</th></tr></thead>
                    <tbody>{listing.jobs.map(job => <tr key={job.ticket}>
                        <td>{job.case ?? "—"}{job.variant && <> ({job.variant})</>}</td>
                        <td><code>{job.ticket}</code></td>
                        <td>{label(job.state)}{job.tag && <> · {job.tag}</>}</td>
                        <td>{pending === job.ticket ? <span role="status">Requesting cancellation…</span>
                            : cancellable.has(job.state) && (confirmation === job.ticket && !refreshError
                                ? <><button type="button" disabled={!!pending} onClick={() => void cancel(job.ticket)}>Confirm cancellation</button>
                                    {" "}<button type="button" onClick={() => setConfirmation("")}>Keep running</button></>
                                : <button type="button" disabled={!!pending || !!refreshError}
                                    onClick={() => setConfirmation(job.ticket)}>Cancel</button>)}</td>
                    </tr>)}</tbody>
                </table></div>
            </section>)}
    </>;
}

createRoot(document.getElementById("dtm-pilot")!).render(<Pilot/>);
