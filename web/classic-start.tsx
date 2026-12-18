import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";
import {adoptionRequest as request} from "./adoption-review";

type Account = {name: string; emails: string[]};
type Machine = {name: string; users: Account[]};
type Schedule = {
    name: string; title: string; file: string; enabled: boolean; reason: string; help: string;
    rows: {id: string; options: string; view: string}[]; machines: Machine[];
    native_url?: string; legacy_url?: string; dtm_url?: string;
};
type Result = {
    id: string; status: "preview" | "running" | "completed" | "failed" | "unknown";
    command: string; output: string; returncode: number | null; truncated: boolean;
};

const api = "/v1/classic-start";
const initial = new URLSearchParams(location.search);
const requestId = /^[a-f0-9]{64}$/;
const preference = (schedule: Schedule) => "opencti.start." + schedule.name;

function defaults(schedule: Schedule) {
    // A saved preference is useful only while this site still lists the exact combination.
    try {
        const saved = JSON.parse(sessionStorage.getItem(preference(schedule)) || "null");
        const machine = schedule.machines.find(item => item.name === saved?.machine);
        const user = machine?.users.find(item => item.name === saved.user);
        if (machine && user && (saved.email === "" || user.emails.includes(saved.email))) {
            return {machine, user, email: String(saved.email), remember: true};
        }
    } catch { /* Storage may be disabled for this tab. */ }
    const machine = schedule.machines[0];
    return {machine, user: machine?.users[0], email: "", remember: false};
}

function Output({result}: {result: Result}) {
    return <>
        {result.command && <pre aria-label="Schedule command">{result.command}</pre>}
        {result.output && <pre aria-label="Schedule output">{result.output}</pre>}
        {result.truncated && <p>Output was truncated. Check the site log for the full report.</p>}
    </>;
}

function Receipt({path, id, initialResult, onReset}: {
    path: string; id: string; initialResult?: Result; onReset: () => void;
}) {
    const [result, setResult] = useState(initialResult);
    const [error, setError] = useState("");
    const [refresh, setRefresh] = useState(0);
    useEffect(() => {
        let stopped = false;
        let timer: number;
        async function check() {
            try {
                const saved = await request<Result>(path + "/" + id);
                if (stopped) return;
                if (saved.id !== id) throw new Error("Receipt mismatch");
                setResult(saved);
                setError("");
                if (saved.status === "running") timer = window.setTimeout(check, 2000);
            } catch {
                if (!stopped) setError("Could not refresh this receipt. Check the site before starting another request.");
            }
        }
        if (requestId.test(id)) void check();
        else setError("This request ID is invalid.");
        return () => { stopped = true; window.clearTimeout(timer); };
    }, [path, id, refresh]);
    const message = {
        preview: "Only a preview was saved. No confirmation is recorded.",
        running: "Schedule command running…",
        completed: "Schedule command completed. Check the schedule for individual test results.",
        failed: "Schedule command failed. Review the output before retrying.",
        unknown: "Outcome unknown. Check the site before starting another request.",
    };
    return <div className="schedule-review">
        <h3>Schedule receipt</h3>
        <p>Request ID <code>{id}</code></p>
        {error && <p role="alert">{error}</p>}
        {result ? <>
            <p role="status">{message[result.status]} {result.returncode !== null && <>Exit code {result.returncode}.</>}</p>
            <Output result={result}/>
        </> : !error && <p role="status">Checking status…</p>}
        <div className="schedule-actions">
            <button type="button" onClick={() => setRefresh(value => value + 1)}>Refresh status</button>
            <button type="button" onClick={onReset}>New request</button>
        </div>
    </div>;
}

function SiteForm({schedule, saved, onBusy}: {schedule: Schedule; saved: string; onBusy: (value: boolean) => void}) {
    const path = api + "/" + encodeURIComponent(schedule.name);
    const [identity, setIdentity] = useState(() => defaults(schedule));
    const {machine, user, email, remember} = identity;
    const [mode, setMode] = useState("run");
    const [selected, setSelected] = useState(() => schedule.rows.map(row => row.id));
    const [preview, setPreview] = useState<Result>();
    const [receipt, setReceipt] = useState(saved);
    const [confirmed, setConfirmed] = useState<Result>();
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);

    function bookmark(id: string) {
        const query = new URLSearchParams({start: schedule.name});
        if (id) query.set("request", id);
        history.replaceState(null, "", "/classic-start?" + query);
    }

    async function submit(confirm?: Result) {
        if (busy || !machine || !user || !selected.length) return;
        setBusy(true);
        onBusy(true);
        setError("");
        const who = {machine: machine.name, user: user.name, email};
        try {
            if (confirm) {
                // Save the lookup key first. A disconnected browser can check the
                // same request without repeating a potentially successful command.
                bookmark(confirm.id);
                const result = await request<Result>(path + "/" + confirm.id + "/confirm");
                if (result.id === confirm.id) setConfirmed(result);
            } else {
                const result = await request<Result>(path + "/preview", {...who, mode, row_ids: selected});
                if (!requestId.test(result.id) || result.status !== "preview") throw new Error("Invalid schedule preview.");
                setPreview(result);
                if (remember) {
                    try { sessionStorage.setItem(preference(schedule), JSON.stringify(who)); }
                    catch { setError("This browser cannot save the selected account."); }
                }
            }
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            if (confirm) setReceipt(confirm.id);
            setBusy(false);
            onBusy(false);
        }
    }

    if (receipt) return <>
        {error && <p role="alert">{error}</p>}
        <Receipt path={path} id={receipt} initialResult={confirmed} onReset={() => {
            bookmark("");
            setReceipt("");
            setPreview(undefined);
            setConfirmed(undefined);
            setError("");
        }}/>
    </>;

    const available = schedule.enabled && machine && user && schedule.rows.length > 0;
    return <form onSubmit={event => { event.preventDefault(); if (!preview) void submit(); }}>
        {!available && <p className="notice">{schedule.reason || "Site launch is unavailable. Ask the operator to register this schedule and its approved accounts."}</p>}
        <fieldset disabled={!available || busy || !!preview} className="schedule-fields">
            <legend>Classic site launch</legend>
            <div className="schedule-rows">
                <label className="schedule-all"><input type="checkbox" aria-label="The whole list"
                    checked={selected.length === schedule.rows.length}
                    onChange={event => setSelected(event.target.checked ? schedule.rows.map(row => row.id) : [])}/>
                    The whole list <small>{selected.length} of {schedule.rows.length} rows selected</small>
                </label>
                {schedule.rows.map(row => <label key={row.id}>
                    <input type="checkbox" checked={selected.includes(row.id)} aria-label={"Select " + row.options + ", " + row.view}
                        onChange={event => setSelected(event.target.checked ? [...selected, row.id] : selected.filter(id => id !== row.id))}/>
                    <code>{row.options}</code><span>{row.view || "Default view"}</span>
                </label>)}
            </div>
            {available && <><div className="schedule-controls">
                <label>Action
                    <select value={mode} onChange={event => setMode(event.target.value)}>
                        <option value="run">Run</option>
                        <option value="dryrun">Site dry run</option>
                        <option value="validate">Validate schedule</option>
                    </select>
                </label>
                <label>Launch machine
                    <select value={machine.name} onChange={event => {
                        const chosen = schedule.machines[event.target.selectedIndex];
                        setIdentity({machine: chosen, user: chosen.users[0], email: "", remember});
                    }}>
                        {schedule.machines.map(item => <option key={item.name}>{item.name}</option>)}
                    </select>
                </label>
                <label>User
                    <select value={user.name} onChange={event => setIdentity({...identity,
                        user: machine.users[event.target.selectedIndex], email: ""})}>
                        {machine.users.map(item => <option key={item.name}>{item.name}</option>)}
                    </select>
                </label>
                <label>Email
                    <select value={email} onChange={event => setIdentity({...identity, email: event.target.value})}>
                        <option value="">No email</option>
                        {user.emails.map(address => <option key={address}>{address}</option>)}
                    </select>
                </label>
            </div>
            <label><input type="checkbox" checked={remember} onChange={event => {
                const checked = event.target.checked;
                setIdentity({...identity, remember: checked});
                if (!checked) {
                    try { sessionStorage.removeItem(preference(schedule)); }
                    catch { setError("This browser could not clear the saved account."); }
                }
            }}/> Remember user and email for this schedule</label>
            <small>Saved on preview for this browser tab only.</small></>}
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {!preview ? <div className="schedule-actions">
            <button className="schedule-primary" type="submit" disabled={!available || busy || !selected.length}>
                {busy ? "Preparing preview…" : "Preview schedule"}
            </button>
            {available && <small>{selected.length ? "Preview stays local. Only confirmation contacts the site." : "Select at least one row."}</small>}
        </div> : <div className="schedule-review">
            <h3>Review schedule request</h3>
            <p>Request ID <code>{preview.id}</code></p>
            <p>Confirming sends this command to {machine.name} as {user.name}.</p>
            {mode === "dryrun" && <p>The site will print the expanded TM commands without launching tests or sending mail.</p>}
            <Output result={preview}/>
            <div className="schedule-actions">
                <button type="button" className="schedule-primary" disabled={busy} onClick={() => void submit(preview)}>
                    {busy ? "Confirming…" : mode === "run" ? "Confirm run" : mode === "dryrun" ? "Confirm dry run" : "Confirm validation"}
                </button>
                <button type="button" disabled={busy} onClick={() => setPreview(undefined)}>Edit selection</button>
            </div>
        </div>}
    </form>;
}

function ClassicStart() {
    const [schedules, setSchedules] = useState<Schedule[]>();
    const [name, setName] = useState(initial.get("start") ?? "");
    const [saved, setSaved] = useState(initial.get("start") ? initial.get("request") || "" : "");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    useEffect(() => {
        request<{schedules: Schedule[]}>(api).then(data => setSchedules(data.schedules))
            .catch(() => setError("Scheduled tests are unavailable. Reload to retry."));
    }, []);
    if (error) return <p role="alert">{error}</p>;
    if (!schedules) return <p role="status">Loading schedules…</p>;
    if (!schedules.length) return <p className="panel notice">No schedules are registered.
        Ask the operator to register a schedule using <code>--classic-schedule</code> or
        {" "}<a href="/launch">submit tests directly</a>.</p>;
    const schedule = name ? schedules.find(item => item.name === name) : schedules[0];
    return <section className="panel" aria-label="Start scheduled tests">
        <div className="schedule-links">
            <label>Schedule
                <select disabled={busy} value={schedule?.name ?? ""} onChange={event => {
                    const selected = event.target.value;
                    setName(selected);
                    setSaved("");
                    history.replaceState(null, "", "/classic-start?start=" + encodeURIComponent(selected));
                }}>
                    {!schedule && <option value="" disabled>Choose a registered schedule</option>}
                    {schedules.map(item => <option key={item.name} value={item.name}>{item.title} ({item.name})</option>)}
                </select>
            </label>
            {schedule?.native_url && <a href={schedule.native_url}>Review native plan</a>}
            {schedule?.legacy_url && <a href={schedule.legacy_url} rel="noreferrer">Open Classic start form</a>}
            {schedule?.dtm_url && <a href={schedule.dtm_url} rel="noreferrer">dTM status</a>}
        </div>
        {schedule ? <>
            <p>Schedule file <code>{schedule.file}</code></p>
            <details className="schedule-help">
                <summary>Schedule help</summary>
                <p>{schedule.help}</p>
                {schedule.native_url && <p>Review native plan opens the approved plan separately in Submit tests.</p>}
            </details>
            <SiteForm key={schedule.name} schedule={schedule} saved={saved} onBusy={setBusy}/>
        </> : <p role="alert">This schedule is unavailable. Choose a registered schedule.</p>}
    </section>;
}

const root = document.getElementById("classic-start");
if (root) createRoot(root).render(<ClassicStart/>);
