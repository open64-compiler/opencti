import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {adoptionRequest as request, ChangeDiff, labels, plans, PromotionProvenance} from "./adoption-review";
import type {Review, State} from "./adoption-review";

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
                {review.promotion && <PromotionProvenance promotion={review.promotion}/>}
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
