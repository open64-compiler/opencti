export type State = "prepared" | "staging" | "ready" | "rolling_back" | "aborted";
type Change = {path: string; role: string; diff: string[] | null; before: {mode: number; sha256: string} | null;
    mode: number; after_sha256: string};
type PromotionCase = {schedule: string; case: string; native_attempt: string; test: string;
    before_sha256: string; candidate_sha256: string; comparison_artifact?: string; filters?: {path: string}[];
    diagnostic?: {baseline: string; exit_code: number; phase?: "compile" | "link"}};
type Promotion = {reviewer: string; reason: string} &
    (PromotionCase | {cases: (PromotionCase & {master_path: string})[]});
export type Review = {id: string; unit: string; base_revision: string; state: State; changes: Change[];
    enrollment?: {test: string; author: string; email: string; comment: string; diagnostic?: {baseline: string}};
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

function CaseProvenance({item}: {item: PromotionCase}) {
    const classic = "/classic-failure-details?" + new URLSearchParams({schedule: item.schedule, case: item.case});
    const tool = item.diagnostic?.phase === "link" ? "linker" : "compiler";
    return <>
        <dt>Saved failure</dt><dd><a href={classic}>{item.test}</a></dd>
        <dt>Native attempt ID</dt><dd><code>{item.native_attempt}</code></dd>
        {item.comparison_artifact && <><dt>{item.diagnostic ? `Compared ${tool} stderr` : "Compared output"}</dt>
            <dd><code>{item.comparison_artifact}</code></dd></>}
        {item.diagnostic && <><dt>Expected {tool} exit</dt><dd>{item.diagnostic.exit_code}</dd></>}
        {item.filters?.length ? <><dt>Output filters</dt><dd><ol>
            {item.filters.map(filter => <li key={filter.path}><code>{filter.path}</code></li>)}
        </ol></dd></> : null}
        <dt>Original SHA-256</dt><dd><code>{item.before_sha256}</code></dd>
        <dt>Proposed SHA-256</dt><dd><code>{item.candidate_sha256}</code></dd>
    </>;
}

export function PromotionProvenance({promotion}: {promotion: Promotion}) {
    return <>
        <dt>Reviewer</dt><dd>{promotion.reviewer}</dd>
        <dt>Reason</dt><dd>{promotion.reason}</dd>
        {"cases" in promotion ? <><dt>Failures</dt><dd className="promotion-provenance">
            {promotion.cases.map(item => <dl key={item.case}>
                <CaseProvenance item={item}/>
                <dt>Git master</dt><dd><code>{item.master_path}</code></dd>
            </dl>)}
        </dd></> : <CaseProvenance item={promotion}/>}
    </>;
}
