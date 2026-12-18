import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Machine = {status:string; mode:string; active:number; available:number; containers:string[]};
type Grant = {slots:number; expires:number};
type Task = {unit:string; machine?:string; endpoint?:{container:string}; transfer_sha256?:string; state:string; run_id?:string; attempts?:{tag:string}[]};
type Job = {owner:string; pool:string; run_key:string; state:string; tasks:Record<string,Task>};
type Snapshot = {
    revision:number; applied:number; sample:number; scheduler:string; role:string;
    machines:Record<string,Machine>; pools:Record<string,string[]>; profiles:Record<string,number>;
    grants:Record<string,Grant>; jobs:Job[];
    recent:{actor:string; route:string; revision:number; request:{reason:string}}[];
};
type Body = Record<string,unknown>;
const meta = (name:string) => document.querySelector<HTMLMetaElement>('meta[name="'+name+'"]')!.content;
const when = (seconds:number) => new Date(seconds*1000).toLocaleString();

async function request(token:string, route:string, body?:Body) {
    const response = await fetch("/v1/dtm/"+route, {
        method: body ? "POST" : "GET",
        headers: {"Authorization":"Bearer "+meta("cti-browser-token"), "X-CTI-Intent":meta("cti-browser-intent"),
                  "X-DTM-Token":token, "Content-Type":"application/json"},
        body: body ? JSON.stringify(body) : undefined,
        cache:"no-store",
    });
    const envelope = await response.json();
    if (!response.ok) throw new Error(envelope.error.message);
    return envelope.data;
}

const actions = ["Enable","Drain","Disable","Grant slots","Change grant","Revoke grant","Add member",
                 "Detach member","Create pool","Delete pool","Remove machine","Register machine"];

function Console({token, logout}:{token:string; logout:()=>void}) {
    const [data, setData] = useState<Snapshot>();
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [pending, setPending] = useState(false);
    const [action, setAction] = useState(actions[0]);
    const [refresh, setRefresh] = useState(0);
    const [retry, setRetry] = useState<{path:string; body:Body}>();
    useEffect(() => {
        if (pending) return;
        let active = true;
        let timer:number;
        async function read() {
            try {
                const result = await request(token,"pools");
                if (active) { setData(result); setError(""); }
            } catch (e) {
                if (active) setError(String(e));
            }
            if (active) timer = window.setTimeout(read,2500);
        }
        void read();
        return () => {active=false; window.clearTimeout(timer);};
    }, [pending,refresh,token]);

    async function send(path:string, body:Body) {
        setPending(true);
        setNotice("");
        try {
            const result = await request(token,path,body);
            setNotice(result.revision ? "Applied revision "+result.revision : "Job "+result.run_key+" · "+result.state);
            setRetry(undefined);
        } catch (e) {
            setNotice(String(e));
            if (e instanceof TypeError || String(e).includes("scheduler")) setRetry({path,body});
        } finally {setPending(false);}
    }

    function change(form:FormData) {
        const host = String(form.get("machine"));
        const pool = String(form.get("pool"));
        let path = "machines/"+host+"/"+action.toLowerCase();
        const body:Body = {operation:crypto.randomUUID(), revision:data!.revision, reason:form.get("reason")};
        if (action === "Register machine") {path="machines"; body.machine=host;}
        if (action === "Remove machine") path="machines/"+host+"/remove";
        if (action === "Create pool") {path="pools"; body.pool=pool;}
        if (action === "Delete pool") path="pools/"+pool+"/delete";
        if (action.includes("member")) {
            path="pools/"+pool+"/members"+(action==="Detach member" ? "/remove" : "");
            body.machine=host;
        }
        if (action==="Revoke grant") path="capacity-grants/"+host+"/revoke";
        if (action==="Grant slots" || action==="Change grant") {
            path=action==="Grant slots" ? "capacity-grants" : "capacity-grants/"+host+"/renew";
            if (action==="Grant slots") body.machine=host;
            body.slots=Number(form.get("slots"));
            body.expires=form.get("expires") ? Math.floor(Date.parse(String(form.get("expires")))/1000) : 0;
        }
        if (["Delete pool","Remove machine","Revoke grant","Detach member"].includes(action)
            && !window.confirm(action+" · "+[form.get("machine"),form.get("pool")].filter(Boolean).join(" / ")+"?")) return;
        void send(path,body);
    }

    const machines = Object.entries(data?.machines ?? {});
    const pools = Object.entries(data?.pools ?? {});
    const choices = action==="Register machine"
        ? Object.keys(data?.profiles ?? {}).filter(host=>!data?.machines[host]) : machines.map(([host])=>host);
    const tasks = data?.jobs.flatMap(job=>Object.values(job.tasks)) ?? [];
    return <>
        <div className="status"><p className="eyebrow">{data ? "Local Docker · "+data.role+" · Java "+data.scheduler.slice(0,8)
            +" · Applied "+data.applied+" of "+data.revision+" · Last probe "+when(data.sample) : "Connecting to the scheduler"}</p>
            <div className="actions"><button onClick={()=>setRefresh(refresh+1)}>Refresh</button><button onClick={logout}>Sign out</button></div></div>
        {error && <p className="error" role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        {retry && <button disabled={pending} onClick={()=>send(retry.path,retry.body)}>Retry same request</button>}
        {data && <>
        <div className="overview-stats">
            <div className="overview-stat"><strong>{pools.length}</strong>Pools</div>
            <div className="overview-stat fixed"><strong>{machines.reduce((n,[,m])=>n+m.available,0)}</strong>Available slots</div>
            <div className="overview-stat"><strong>{machines.reduce((n,[,m])=>n+m.active,0)}</strong>Running units</div>
            <div className="overview-stat changed"><strong>{tasks.filter(t=>t.state==="queued").length}</strong>Queued units</div>
        </div>
        <section className="panel"><div className="panel-head"><h2>Machine capacity</h2><span>Linux ARM64 · native regression</span></div>
        <div className="table-scroll"><table><thead><tr>{["Machine","Docker containers","Pools","Status","Granted / CPUs","Active","Free","Grant expires"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{machines.map(([host,m])=>{
            const g=data.grants[host];
            return <tr key={host}><th>{host}</th>
            <td>{m.containers.length ? m.containers.map(id=><div key={id}><code title={id}>{id.slice(0,12)}</code></div>) : "—"}</td>
            <td>{pools.filter(([,members])=>members.includes(host)).map(([p])=>p).join(", ")||"None"}</td>
            <td className={m.status==="ready"?"ready":""}>{m.status}</td><td>{g?.slots??0} / {data.profiles[host]}</td>
            <td>{m.active}</td><td>{m.available}</td><td>{g ? g.expires ? when(g.expires) : "Permanent" : "—"}</td></tr>;
        })}</tbody></table></div>
        <p className="notice">{pools.map(([p,members])=>p+" ("+members.length+")").join(" · ")}. Each machine shares one grant across its pools.</p>
        </section>
        {data.role==="admin" && <section className="panel">
            <div className="panel-head"><h2>Manage capacity</h2><span>Draining lets active work finish.</span></div>
            <form className="filters" onSubmit={e=>{e.preventDefault();change(new FormData(e.currentTarget));}}>
                <label>Action<select value={action} onChange={e=>setAction(e.target.value)}>{actions.map(a=><option key={a}>{a}</option>)}</select></label>
                {!action.includes("pool") && <label>Machine<select required name="machine">{choices.map(h=><option key={h}>{h}</option>)}</select></label>}
                {action==="Create pool" ? <label>New pool<input required name="pool"/></label> :
                 (action.includes("member")||action==="Delete pool") && <label>Pool<select name="pool">{pools.map(([p])=><option key={p}>{p}</option>)}</select></label>}
                {["Grant slots","Change grant"].includes(action) && <>
                    <label>Slots<input required type="number" name="slots" min="1" max="64" defaultValue="1"/></label>
                    <label>Expires locally (optional)<input type="datetime-local" name="expires"/></label></>}
                <label className="wide">Reason<input required name="reason" maxLength={240}/></label>
                <button className="primary" disabled={pending||!!error||data.applied!==data.revision}>Apply change</button>
            </form>
            <details><summary>Recent changes</summary><ol>{data.recent.map(r=><li key={r.revision}>#{r.revision} · {r.actor} · {r.route} · {r.request.reason}</li>)}</ol></details>
        </section>}
        <section className="panel"><div className="panel-head"><h2>Submit tests</h2><span>Use a pinned plan from this store.</span></div>
        <form className="filters" onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);
            void send("jobs",{plan:form.get("plan"), pool:form.get("pool"), run_key:form.get("run_key")});}}>
            <label className="wide">Plan ID<input required pattern="[a-f0-9]{64}" name="plan"/></label>
            <label>Pool<select name="pool">{pools.map(([p])=><option key={p}>{p}</option>)}</select></label>
            <label>Run key<input required maxLength={64} name="run_key"/></label>
            <button className="primary" disabled={pending||!!error}>Queue plan</button>
        </form>
        {!data.jobs.length && <p className="notice">No submissions yet.</p>}
        {data.jobs.slice().reverse().map(job=><div key={job.run_key} className="detail-body">
            <div className="status"><h3>{job.run_key} · {job.pool} · {job.state}</h3>
            {["running","queued"].includes(job.state) && <button disabled={pending} onClick={()=>{if(confirm("Cancel "+job.run_key+"?")) void send("jobs/"+job.run_key+"/cancel",{});}}>Cancel job</button>}</div>
            <ul>{Object.values(job.tasks).map(t=><li key={t.unit}>{t.unit} · {t.machine??"Waiting for placement"}
                {t.endpoint && <span title={t.endpoint.container}> · Docker <code>{t.endpoint.container.slice(0,12)}</code></span>}
                {" · "}{t.state} {t.attempts?.map(a=>a.tag).join(", ")}
                {t.transfer_sha256 && <span title={t.transfer_sha256}> · Evidence verified </span>}
                {t.run_id && <a href={"/?run="+t.run_id}>Results</a>}</li>)}</ul>
        </div>)}</section></>}
    </>;
}

function Page() {
    const [token,setToken] = useState("");
    return token ? <Console token={token} logout={()=>setToken("")}/> :
        <section className="panel"><div className="panel-head"><h2>Connect to the local scheduler</h2></div>
            <form className="filters" onSubmit={e=>{e.preventDefault();setToken(String(new FormData(e.currentTarget).get("token")));}}>
                <label className="wide">Pool credential<input required type="password" name="token" autoComplete="off"/></label>
                <button className="primary">Connect</button>
            </form><p className="notice">Use a client credential to submit plans or an administrator credential to change capacity. Credentials stay in this tab until sign-out or reload.</p>
        </section>;
}
createRoot(document.getElementById("dtm-pools")!).render(<Page/>);
