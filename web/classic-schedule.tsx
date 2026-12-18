import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

const labels = {
    old_log: "Include older logs",
    show_setup: "Show setup gaps",
    show_version: "Compiler versions",
    time_taken: "Run durations",
    actions: "Actions column",
    cellcolor: "Schedule colors",
};
type Option = keyof typeof labels;
type Options = Partial<Record<Option, boolean>>;
type Entry = {id: string; title: string};
type Cell = {day: string; status: string; href: string | null; counts: [number, number] | null; stamp: string; duration: string};
type Schedule = {
    title: string;
    as_of: string;
    options: Record<Option, boolean>;
    columns: {label: string; version: string}[];
    rows: {options: string; tag: string; option_href: string | null; tmout: string | null; actions: string;
           cells: (Cell | null)[]; color_class: string}[];
    totals: {failed: number; total: number; percent: string; cumulative: string; elapsed: string}[];
    links: Record<string, string | null>;
    extra_files: {label: string; href: string}[];
    builds: {unit: string; harness: string; report: string}[];
    triage_logs: {label: string; href: string}[];
    menu: {href: string; label: string}[];
};

const states: Record<string, string> = {
    passed: "Passed", failed: "Failures", running: "Running",
    setup: "Setup", outdated: "Old log", unavailable: "Unavailable",
};
const optionKeys = Object.keys(labels) as Option[];
const initial = new URLSearchParams(location.search);
const initialOptions = Object.fromEntries(optionKeys.flatMap(key =>
    initial.get(key) === "0" || initial.get(key) === "1" ? [[key, initial.get(key) === "1"]] : []
)) as Options;

async function get<T>(path: string, signal: AbortSignal): Promise<T> {
    const response = await fetch(path, {signal, cache: "no-store"});
    const packet = await response.json();
    if (!response.ok) throw new Error(packet.error?.message || "The schedule could not be read.");
    return packet.data;
}

function Link({href, children}: {href?: string | null; children: React.ReactNode}) {
    return href ? <a href={href}>{children}</a> : <>{children}</>;
}

function Matrix({data}: {data: Schedule}) {
    const opts = data.options;
    const actions = [
        {label: "Show failures", href: data.links.failures},
        {label: "Schedule file", href: data.links.schedule},
        {label: "Start tests", href: data.links.start},
        {label: "Scheduler", href: data.links.scheduler},
        {label: "Option reference", href: "/registries#options"},
        ...data.extra_files.map(file => ({label: "File · " + file.label, href: file.href})),
        ...data.builds.flatMap(pair => [
            {label: "Harness output · " + pair.unit, href: pair.harness},
            {label: "Build report · " + pair.unit, href: pair.report},
        ]),
        ...data.triage_logs.map(log => ({label: "Triage log · " + log.label, href: log.href})),
        ...data.menu,
    ].filter(item => item.href);
    return <section className="panel" aria-labelledby="schedule-title">
        <div className="panel-head">
            <h2 id="schedule-title">{data.title}</h2>
            <time dateTime={data.as_of}>{data.as_of.replace("T", " ").replace(/([+-]\d{2}:\d{2})$/, " UTC$1")}</time>
        </div>
        {actions.length > 0 && <nav aria-label="Classic schedule links" className="schedule-links">
            {actions.map((item, index) => <Link key={index} href={item.href}>{item.label}</Link>)}
        </nav>}
        {!data.links.start && <p>Start tests unavailable. Ask the dashboard operator to register the site with
            <code> --classic-start-config</code> or bind a native plan with <code>--classic-launch</code>.</p>}
        <div className="table-scroll">
            <table className="schedule-table">
                <thead><tr>
                    <th scope="col">Options file / view</th>
                    {data.columns.map((column, index) => <th key={index} scope="col">
                        {column.label}<small>Fail / total</small>{column.version && <small>{column.version}</small>}
                    </th>)}
                    <th scope="col">TM output</th>{opts.actions && <th scope="col">Actions</th>}
                </tr></thead>
                <tbody>{data.rows.map(row => <tr key={row.color_class} className={opts.cellcolor ? row.color_class : undefined}>
                    <th scope="row"><Link href={row.option_href}>{row.options}</Link><small>{row.tag}</small></th>
                    {row.cells.map((cell, index) => <td key={index}>{cell && <>
                        <Link href={cell.href}><span className="schedule-state" data-state={cell.status}>
                            {states[cell.status] ?? cell.status}
                        </span></Link>
                        {cell.stamp && <small>{cell.stamp}</small>}
                        {cell.counts && <div>{cell.counts.join(" / ")}</div>}
                        {opts.time_taken && cell.duration && <small>{cell.duration}</small>}
                    </>}</td>)}
                    <td>{row.tmout && <Link href={row.tmout}>TM log</Link>}</td>
                    {opts.actions && <td className="schedule-actions">{row.actions}</td>}
                </tr>)}</tbody>
                <tfoot><tr>
                    <th scope="row">Total<small>Failure %</small>
                        {opts.time_taken && <><small>Cumulative time</small><small>Elapsed time</small></>}
                    </th>
                    {data.totals.map((total, index) => <td key={index}>
                        <strong>{total.failed} / {total.total}</strong>
                        <small className="schedule-percent">{total.percent && total.percent + " %"}</small>
                        {opts.time_taken && <><small>{total.cumulative}</small><small>{total.elapsed}</small></>}
                    </td>)}
                    <td></td>{opts.actions && <td></td>}
                </tr></tfoot>
            </table>
        </div>
    </section>;
}

function ClassicSchedule() {
    const [entries, setEntries] = useState<Entry[]>([]);
    const [selected, setSelected] = useState("");
    const [overrides, setOverrides] = useState(initialOptions);
    const [data, setData] = useState<Schedule | null>(null);
    const [error, setError] = useState("");
    useEffect(() => {
        const controller = new AbortController();
        get<{schedules: Entry[]}>("/v1/classic-schedules", controller.signal).then(({schedules}) => {
            if (controller.signal.aborted) return;
            setEntries(schedules);
            const named = schedules.find(entry => entry.id === initial.get("schedule"));
            if (initial.has("schedule") && !named) setError("This schedule is not registered. Choose a schedule.");
            else setSelected(named?.id ?? schedules[0]?.id ?? "");
        }).catch(err => {
            if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Schedule list unavailable.");
        });
        return () => controller.abort();
    }, []);
    useEffect(() => {
        if (!selected) return;
        const controller = new AbortController();
        let timer: ReturnType<typeof setTimeout> | undefined;
        const query = new URLSearchParams();
        for (const [key, value] of Object.entries(overrides)) query.set(key, value ? "1" : "0");
        const browserQuery = new URLSearchParams(query);
        browserQuery.set("schedule", selected);
        history.replaceState(null, "", "?" + browserQuery);
        async function update() {
            try {
                const body = await get<Schedule>("/v1/classic-schedules/" + encodeURIComponent(selected) + "?" + query,
                                                 controller.signal);
                if (!controller.signal.aborted) {
                    setData(body);
                    setError("");
                }
            } catch (err) {
                if (!controller.signal.aborted) setError(err instanceof Error ? err.message : "Schedule unavailable.");
            }
            if (!controller.signal.aborted) timer = setTimeout(() => void update(), 5000);
        }
        void update();
        return () => {
            controller.abort();
            clearTimeout(timer);
        };
    }, [selected, overrides]);
    return <>
        {entries.length > 0 && <div className="filters schedule-controls">
            <div className="field">
                <label htmlFor="classic-schedule-picker">Schedule</label>
                <select id="classic-schedule-picker" value={selected} onChange={event => {
                    setSelected(event.target.value);
                    setData(null);
                    setOverrides({});
                }}>
                    {!selected && <option value="">Choose a schedule</option>}
                    {entries.map(entry => <option value={entry.id} key={entry.id}>{entry.title}</option>)}
                </select>
            </div>
            {data && <fieldset className="schedule-options"><legend>Display</legend>
                {optionKeys.map(key => <label key={key}>
                    <input type="checkbox" checked={overrides[key] ?? data.options[key]}
                           onChange={event => setOverrides({...overrides, [key]: event.target.checked})}/> {labels[key]}
                </label>)}
            </fieldset>}
        </div>}
        {error && <p className="notice" role="status">{data ? "Showing the last saved view. " : ""}{error}</p>}
        {data ? <Matrix data={data}/> : !error && <p className="notice" role="status">Loading schedule…</p>}
    </>;
}

createRoot(document.getElementById("classic-schedule")!).render(<ClassicSchedule/>);
