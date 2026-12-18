import {useEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {adoptionRequest as request, ChangeDiff, labels, plans, PromotionProvenance} from "./adoption-review";
import type {Review, State} from "./adoption-review";
import {GitSources} from "./git-sources";
import {EnrollmentForm} from "./enrollment-form";

type Registration = {tests: string[]; bindings: Record<string, string>; catalog_only: boolean; partial: boolean};

function EnrollmentCatalog({id}: {id: string}) {
    const [registration, setRegistration] = useState<Registration>();
    const [checking, setChecking] = useState(false);
    const [error, setError] = useState("");

    async function check() {
        setChecking(true);
        setError("");
        setRegistration(undefined);
        try {
            setRegistration(await request<Registration>(plans + "/" + id + "/catalog"));
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            setChecking(false);
        }
    }
    return <section aria-labelledby="catalog-heading">
        <h3 id="catalog-heading">Check enrollment in the test catalog</h3>
        <p>Resolve a native plan using the original inputs, your adoption configuration and
            {" "}<code>--generation {id}</code>. Staging alone leaves the catalog unchanged.</p>
        <button type="button" onClick={check} disabled={checking}>{checking ? "Checking…" : "Check catalog"}</button>
        {error && <p role="alert">{error}</p>}
        {registration && <>
            {registration.partial && <p className="notice">Some result stores could not be verified.</p>}
            {registration.catalog_only && <p>Submission is disabled on this dashboard.</p>}
            <p role="status">{registration.tests.length
                ? "Tests in this unit with a matching plan for this generation"
                : "No matching plan for this generation. Check the resolved selection and preset."}</p>
            {registration.tests.length > 0 && <>
                <p>Review the compiler, preset and worker in Submit tests before running.</p>
                <ul>{registration.tests.map(test => <li key={test}>
                    <code>{test}</code>{" "}
                    <a href={"/all-tests?q=" + encodeURIComponent(test)}>All tests</a>{" · "}
                    {registration.bindings[test]
                        ? <a href={"/launch?" + new URLSearchParams({test, binding: registration.bindings[test]})}>Submit tests</a>
                        : <span>Submission currently unavailable</span>}
                </li>)}</ul>
            </>}
        </>}
    </section>;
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

    function clearReview() {
        setConfirmWithdrawal(false);
        setError("");
        setReview(undefined);
        history.replaceState(null, "", location.pathname);
    }

    async function preview(body?: object) {
        clearReview();
        setBusy(true);
        try {
            const prepared = await request<Review>(body ? plans + "/regression" : plans, body ?? {draft: draft.trim()});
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
        <GitSources/>
        <EnrollmentForm busy={busy} onPreview={preview} onEdit={clearReview}/>
        <div><a href="/registries#options" target="_blank" rel="noopener">Browse test options</a></div>
        <details className="panel adoption-draft">
            <summary>Open an enrollment draft</summary>
            <form onSubmit={event => {event.preventDefault(); void preview();}}>
                <label className="field">Draft name
                    <input required pattern="[A-Za-z0-9_\x2D]{1,64}" maxLength={64}
                        aria-describedby="adoption-draft-help" value={draft} disabled={busy}
                        onChange={event => {clearReview(); setDraft(event.target.value);}}/>
                </label>
                <button type="submit" disabled={busy}>Review draft</button>
            </form>
            <p id="adoption-draft-help">Enter the name of a configured Git draft without its .json extension.
                Use this option for an prepared regression, application, benchmark or script suite.</p>
        </details>
        {busy && <p className="notice" role="status">Working…</p>}
        {error && <p className="notice" role="alert">{error}</p>}
        {review && <section className="panel adoption-review" aria-labelledby="adoption-review-heading">
            <div className="panel-head"><h2 tabIndex={-1} ref={heading} id="adoption-review-heading">{review.unit}</h2></div>
            <dl>
                <dt>Status</dt><dd role="status">{labels[review.state]}</dd>
                <dt>Git revision</dt><dd><code>{review.base_revision}</code></dd>
                <dt>Review ID</dt><dd><code>{review.id}</code></dd>
                {review.enrollment && <>
                    <dt>Test</dt><dd>{review.enrollment.test}</dd>
                    {review.enrollment.author && <><dt>Author</dt><dd>{review.enrollment.author}</dd></>}
                    {review.enrollment.email && <><dt>Email</dt><dd>{review.enrollment.email}</dd></>}
                    {review.enrollment.comment && <><dt>Comment</dt><dd>{review.enrollment.comment}</dd></>}
                    {review.enrollment.diagnostic && <><dt>Compiler diagnostic</dt><dd>Register{" "}
                        <code>{review.enrollment.diagnostic.baseline}</code> in regression-suite.json before resolving.</dd></>}
                </>}
                {review.promotion && <PromotionProvenance promotion={review.promotion}/>}
            </dl>
            {review.state === "ready" && !review.promotion && <EnrollmentCatalog key={review.id} id={review.id}/>}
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
