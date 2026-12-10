import {useState} from "react";
import {adoptionRequest, ChangeDiff, labels, plans, PromotionProvenance} from "./adoption-review";
import type {Review, State} from "./adoption-review";

export function BaselinePromotionReview({endpoint, cases}: {endpoint: string; cases?: string[]}) {
    const [reviewer, setReviewer] = useState("");
    const [reason, setReason] = useState("");
    const [review, setReview] = useState<Review>();
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const promotion = review?.promotion;
    const selection = cases && [...cases].sort().join();
    const draftChanged = Boolean(promotion &&
        (reviewer.trim() !== promotion.reviewer || reason.trim() !== promotion.reason ||
         ("cases" in promotion && promotion.cases.map(item => item.case).sort().join() !== selection)));

    async function preview() {
        setBusy(true);
        setError("");
        setReview(undefined);
        try {
            setReview(await adoptionRequest<Review>(endpoint, cases ? {reviewer, reason, cases} : {reviewer, reason}));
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

    return <>
        <form onSubmit={event => {event.preventDefault(); void preview();}}>
            <label className="field">Reviewer
                <input required maxLength={100} value={reviewer} disabled={busy} onChange={event => setReviewer(event.target.value)}/>
            </label>
            <label className="field">Reason
                <input required maxLength={500} value={reason} disabled={busy} onChange={event => setReason(event.target.value)}/>
            </label>
            <button type="submit" disabled={busy || (cases !== undefined && cases.length < 2)}>Preview promotion</button>
        </form>
        {busy && <p role="status">Working…</p>}
        {error && <p role="alert">{error}</p>}
        {review && promotion && <>
            <dl className="classic-metadata">
                <dt>Status</dt><dd role="status">{labels[review.state]}</dd>
                <dt>Git revision</dt><dd><code>{review.base_revision}</code></dd>
                <PromotionProvenance promotion={promotion}/>
            </dl>
            {review.changes.map(change => <ChangeDiff key={change.path} change={change}/>)}
            <p>{cases ? "Staging publishes one generation after every reviewed baseline is in place. The saved failures keep their original masters."
                : "Staging creates a baseline generation for future plans. The saved failure keeps its original master."}</p>
            {draftChanged && <p role="status">{cases ? "Preview your updated selection, reviewer, or reason before staging."
                : "Preview the updated reviewer or reason before staging."}</p>}
            <div className="classic-detail-links">
                {(review.state === "prepared" || review.state === "staging") && <button type="button" disabled={busy || draftChanged}
                    onClick={() => void stage(review)}>Stage baseline generation</button>}
                <a href={`/test-adoption#${review.id}`}>Open saved generation review</a>
            </div>
        </>}
    </>;
}
