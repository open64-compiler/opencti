export type State = "prepared" | "staging" | "ready" | "rolling_back" | "aborted";
type Change = {path: string; role: string; diff: string[] | null; before: {mode: number; sha256: string} | null;
    mode: number; after_sha256: string};
type Promotion = {reviewer: string; reason: string; schedule: string; case: string; native_attempt: string;
    test: string; before_sha256: string; candidate_sha256: string};
export type Review = {id: string; unit: string; base_revision: string; state: State; changes: Change[];
    promotion?: Promotion};

export const plans = "/v1/adoption-plans";
export const labels: Record<State, string> = {prepared: "Ready for review", staging: "Staging incomplete",
    ready: "Ready to use", rolling_back: "Withdrawal incomplete", aborted: "Withdrawn"};
const roles: Record<string, string> = {source: "Source", master: "Baseline", settings: "Unit settings",
    parent_enrollment: "Parent group"};
const meta = (name: string) => document.querySelector<HTMLMetaElement>(`meta[name="${name}"]`)?.content ?? "";

export async function adoptionRequest<T>(path: string, body?: object): Promise<T> {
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

export function ChangeDiff({change}: {change: Change}) {
    return <details className="adoption-change" open>
        <summary><strong>{roles[change.role]}</strong> <code>{change.path}</code></summary>
        {change.before?.mode !== change.mode && <p>File mode {change.before?.mode.toString(8) ?? "new"}
            {" → "}{change.mode.toString(8)}</p>}
        {change.diff?.length ? <pre>{change.diff.join("")}</pre>
            : change.diff === null && <dl><dt>Previous SHA-256</dt><dd><code>{change.before?.sha256 ?? "New file"}</code></dd>
                <dt>Reviewed SHA-256</dt><dd><code>{change.after_sha256}</code></dd></dl>}
    </details>;
}

export function PromotionProvenance({promotion}: {promotion: Promotion}) {
    const classic = "/classic-failure-details?" + new URLSearchParams({schedule: promotion.schedule, case: promotion.case});
    return <>
        <dt>Saved failure</dt><dd><a href={classic}>{promotion.test}</a></dd>
        <dt>Native attempt ID</dt><dd><code>{promotion.native_attempt}</code></dd>
        <dt>Reviewer</dt><dd>{promotion.reviewer}</dd>
        <dt>Reason</dt><dd>{promotion.reason}</dd>
        <dt>Original SHA-256</dt><dd><code>{promotion.before_sha256}</code></dd>
        <dt>Proposed SHA-256</dt><dd><code>{promotion.candidate_sha256}</code></dd>
    </>;
}
