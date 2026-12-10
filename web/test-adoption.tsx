import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";

type State = "prepared" | "staging" | "ready" | "rolling_back" | "aborted";
type Change = {path: string; role: string; diff: string[] | null; before: {mode: number; sha256: string} | null;
    mode: number; after_sha256: string};
type Review = {id: string; unit: string; base_revision: string; state: State; changes: Change[]};

const plans = "/v1/adoption-plans";
const labels: Record<State, string> = {prepared: "Ready for review", staging: "Staging incomplete",
    ready: "Ready to use", rolling_back: "Withdrawal incomplete", aborted: "Withdrawn"};
const roles: Record<string, string> = {source: "Source", master: "Baseline", settings: "Unit settings",
    parent_enrollment: "Parent group"};
const meta = (name: string) => document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`)?.content ?? "";

async function request<T>(path: string, body?: {draft: string}): Promise<T> {
    const response = await fetch(path, {
        method: "POST",
        cache: "no-store",
        headers: {
            Authorization: "Bearer " + meta("cti-browser-token"),
            "X-CTI-Intent": meta("cti-browser-intent"),
            ...(body && {"Content-Type": "application/json"}),
        },
        ...(body && {body: JSON.stringify(body)}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message ?? "The request failed.");
    return result.data;
}

function ChangeDiff({change}: {change: Change}) {
    return <details className="adoption-change" open>
        <summary><strong>{roles[change.role]}</strong> <code>{change.path}</code></summary>
        {change.before?.mode !== change.mode && <p>File mode {change.before?.mode.toString(8) ?? "new"}
            {" → "}{change.mode.toString(8)}</p>}
        {change.diff?.length ? <pre>{change.diff.join("")}</pre>
            : change.diff === null && <dl><dt>Previous SHA-256</dt><dd><code>{change.before?.sha256 ?? "New file"}</code></dd>
                <dt>Reviewed SHA-256</dt><dd><code>{change.after_sha256}</code></dd></dl>}
    </details>;
}

function Adoption() {
    const [draft, setDraft] = useState("");
    const [review, setReview] = useState<Review>();
    const [busy, setBusy] = useState(false);
    const [confirmWithdrawal, setConfirmWithdrawal] = useState(false);
    const [error, setError] = useState("");
    const heading = useRef<HTMLHeadingElement>(null);

    useEffect(() => {
        const id = location.hash.slice(1);
        if (!/^[0-9a-f]{64}$/.test(id)) return;
        setBusy(true);
        request<Review>(`${plans}/${id}/review`)
            .then(setReview)
            .catch(problem => setError(problem.message))
            .finally(() => setBusy(false));
    }, []);

    useEffect(() => {
        if (review) heading.current?.focus();
    }, [review]);

    async function preview() {
        setBusy(true);
        setConfirmWithdrawal(false);
        setError("");
        setReview(undefined);
        history.replaceState(null, "", location.pathname);
        try {
            const prepared = await request<Review>(plans, {draft: draft.trim()});
            history.replaceState(null, "", "#" + prepared.id);
            setReview(prepared);
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            setBusy(false);
        }
    }

    async function update(current: Review, action: "apply" | "rollback") {
        setBusy(true);
        setError("");
        setConfirmWithdrawal(false);
        try {
            const result = await request<{state: State}>(`${plans}/${current.id}/${action}`);
            setReview({...current, state: result.state});
        } catch (problem) {
            setError((problem as Error).message);
            try {
                setReview(await request<Review>(`${plans}/${current.id}/review`));
            } catch {
                // Keep the last verified review so its ID remains available to the operator.
            }
        } finally {
            setBusy(false);
        }
    }

    return <>
        <section className="panel adoption-draft" aria-labelledby="adoption-draft-heading">
            <h2 id="adoption-draft-heading">Open an enrollment draft</h2>
            <form onSubmit={event => {event.preventDefault(); void preview();}}>
                <label className="field">Draft name
                    <input required pattern="[A-Za-z0-9_\x2D]{1,64}" maxLength={64}
                        aria-describedby="adoption-draft-help" value={draft} disabled={busy}
                        onChange={event => setDraft(event.target.value)}/>
                </label>
                <button type="submit" disabled={busy}>Review draft</button>
            </form>
            <p id="adoption-draft-help">Enter the name of a configured local draft without its .json extension.</p>
        </section>
        {busy && <p className="notice" role="status">Working…</p>}
        {error && <p className="notice" role="alert">{error}</p>}
        {review && <section className="panel adoption-review" aria-labelledby="adoption-review-heading">
            <div className="panel-head"><h2 tabIndex={-1} ref={heading} id="adoption-review-heading">{review.unit}</h2></div>
            <dl>
                <dt>Status</dt><dd role="status">{labels[review.state]}</dd>
                <dt>Git revision</dt><dd><code>{review.base_revision}</code></dd>
                <dt>Review ID</dt><dd><code>{review.id}</code></dd>
            </dl>
            {review.changes.map(change => <ChangeDiff key={change.path} change={change}/>)}
            <div className="adoption-actions">
                {(["prepared", "staging"] as State[]).includes(review.state) && <button type="button" disabled={busy}
                    onClick={() => void update(review, "apply")}>
                    {review.state === "prepared" ? "Stage reviewed changes" : "Resume staging"}
                </button>}
                {review.state !== "aborted" && review.state !== "prepared" && (confirmWithdrawal
                    ? <><button type="button" disabled={busy} onClick={() => void update(review, "rollback")}>Confirm withdrawal</button>
                        <button type="button" onClick={() => setConfirmWithdrawal(false)}>Keep review</button></>
                    : <button type="button" disabled={busy} onClick={() => setConfirmWithdrawal(true)}>
                        Withdraw generation
                    </button>)}
            </div>
        </section>}
    </>;
}

createRoot(document.getElementById("test-adoption")!).render(<Adoption/>);
