import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

type Load = {cores:number; host_cores?:number; cpus:number; at:number; idle:number; memory_mib:number; disk_mib:number; swap_used:number; transport:string};
type Policy = {priority:number; max_priority:number; slots:number; default_pool:string; pools:string[]};
type Machine = {compiler?:string; linux_toolchain?:string; os?:string; service?:string; device_type?:string; arch:string; load?:Load; status:string; mode:string; active:number; inactive:number; paused:number; available:number; processes:number[]; containers:string[]};
type GPU = {uuid:string; model:string; target:string; memory_mib:number; used_mib:number|null; utilization:number|null; driver:string};
type GPURequirements = {device_type:"gpu"; gpu_count:number; cpu_slots:number; target:string; memory_mib:number; model:string|null; platform:string; timeout_seconds:number};
type CPUPlan = {id:string; compiler:string; toolchain:string; platform:string; units:string[]; test_count:number};
type Frontend = {image:string; revision?:string; profiler:string; state?:string; cuda_sha256?:string};
type GPUPlan = {id:string; test:string; requirements:GPURequirements; frontend?:Frontend};
type PipelineOptions = {sources:{id:string; test:string; target:string; memory_mib:number}[];
    frontends:{id:string; image:string; revision?:string}[]; profilers:string[]};
type GPUClaim = {run_key:string; machine:string; state:string};
type HardwareHost = {label:string; profiles:string[]; identity_type:string; identities:string[]; nvcc:string|null; nsys?:string|null;
    gpu:{enabled?:boolean; at:number; observed_at?:number; state:"pending"|"detected"|"no_devices"|"unavailable"; devices:GPU[]; toolkit:string|null; nsys_version?:string}};
type Grant = {slots:number; expires:number};
type Pause = {sequence:number; state:string; completed?:number; expires?:number};
type Task = {case_count?:number; pause?:Pause; gpu_result?:unknown; identity?:string; pending_finish?:number; gpu_uuid?:string; retryable?:boolean; error?:string; unit:string; machine?:string; endpoint?:{container?:string; process?:string; worker_pid:number}; transfer_sha256?:string; state:string; run_id?:string; attempts?:{tag:string}[]};
type Job = {retry_lost?:boolean; retry_pending?:boolean; retry_error?:string; cancel_requested?:boolean; resume_pending?:boolean; resume_unstarted?:boolean; queue_restores?:number; ticket:string; gpu_job?:boolean; frontend?:Frontend; requirements?:GPURequirements|{device_type:"cpu"; cpu_slots:number; platform:string; compiler?:string; linux_toolchain?:string}; queue_reason?:string; arch?:string; priority?:number; retry_of?:string; retry_key?:string; attempt?:number; owner:string; pool:string; run_key:string; state:string; tasks:Record<string,Task>};
type Reservation = {keep_after_return?:boolean; inactive_since?:number; source_machine?:string; gpu_uuid?:string; priority?:number; task?:{run_key:string; identity:string}; mail_pending?:string[]; operation:string; owner:string; machine:string; profiles:string[]; reason:string;
    state:string; deadline:number; expires?:number; ended?:number};
type Campaign = {state:string; totals:number[]|null; jobs:string[]; completed_units:number; unit_count:number};
type Snapshot = {
    host_authority?:Record<string,string>;
    host_claims?:Record<string,string>;
    campaigns:Record<string,Campaign>;
    reservation_mail_enabled?:boolean; performance_hosts:string[]; reservations:Reservation[]; offline_seconds:number;
    backend:"linux"|"docker"; platform:string; actor:string; policies:Record<string,Policy>; revision:number; applied:number; sample:number; scheduler:string; role:string;
    capacity_percent:number; worker_limits:Record<string,number>;
    machines:Record<string,Machine>; pools:Record<string,string[]>; profiles:Record<string,number>;
    grants:Record<string,Grant>; jobs:Job[]; hardware?:HardwareHost[]; gpu_claims?:Record<string,GPUClaim>; gpu_plans?:GPUPlan[]; cpu_plans?:CPUPlan[]; pipeline_options?:PipelineOptions;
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

function PauseControl({job,task,pending,send}:{job:Job; task:Task; pending:boolean; send:(path:string,body:Body)=>void}) {
    const p = task.pause;
    const resuming = p?.state==="resuming";
    const resume = p?.state==="paused" || p?.state==="requested" || resuming;
    const sequence = (p?.sequence??0) + (resume ? 0 : 1);
    if (job.state!=="running" || task.state!=="running" || task.pending_finish!==undefined)
        return p?.state==="expired" ? <span> · Pause expired, remaining cases cancelled</span> : null;
    return <div className="actions">
        {p?.state==="requested" && <span>Waiting for the current case to finish</span>}
        {(resuming || p?.state==="paused") && <span>{resuming ? "Waiting for a slot" : "Paused"} · {p?.completed}/{task.case_count} cases complete · expires {when(p?.expires!)}</span>}
        <button disabled={pending || resuming} onClick={()=>send("jobs/"+job.run_key+(resume?"/resume":"/pause"),
            {ticket:job.ticket,identity:task.identity,sequence})}>
            {p?.state==="requested" ? "Withdraw pause" : resume ? "Resume unit" : "Pause after case"}
        </button>
        {!resume && <small>Up to 4 minutes total. Unfinished cases are cancelled if time runs out.</small>}
    </div>;
}

function CampaignStatus({campaign}:{campaign:Campaign}) {
    const {state, totals, jobs, completed_units, unit_count} = campaign;
    return <p>Campaign {state} · {completed_units}/{unit_count} units completed
        {totals && <> · {totals[0]} tests · {totals[1]} passed · {totals[2]} failed</>}
        {" · "}<a href={"#job-"+jobs[jobs.length-1]}>Attempt {jobs.length}</a></p>;
}

function Hardware({data}:{data:Snapshot}) {
    return <section className="panel hardware-panel" aria-labelledby="hardware-heading">
        <div className="panel-head"><h2 id="hardware-heading">Physical hardware and execution profiles</h2><span>Managed CPU capacity and discovered CUDA devices</span></div>
        {(data.hardware??[]).map((host,index)=>{
            const profiles=host.profiles.map(name=>({name,machine:data.machines[name]}));
            const loads=profiles.map(p=>p.machine?.load).filter((load): load is Load=>!!load);
            const cores=loads.length ? Math.max(...loads.map(load=>Math.min(load.cores,load.host_cores??load.cores))) : null;
            const threads=loads.length ? Math.max(...loads.map(load=>load.cpus)) : null;
            const devices=host.gpu.devices;
            const state=host.gpu.state;
            return <article className="hardware-host" key={host.label+index}>
                <div className="hardware-title"><h3>{host.label}</h3><span>{profiles.find(p=>p.machine)?.machine.arch??"Architecture unavailable"} · {cores===null ? "Core count unavailable" : `${cores} physical cores · ${threads} logical CPUs`}</span></div>
                <p className="hardware-identities">{host.identities.length ? <>{host.identity_type} {host.identities.map(id=><code key={id} title={id}>{id.slice(0,12)}</code>)}</> : "Host identity awaiting probe"}</p>
                <div className="hardware-profiles" aria-label="CPU execution profiles">
                    {profiles.map(({name,machine})=><div className="hardware-profile" key={name}>
                        <strong>{name}</strong><span>Native CPU · {machine?.os??"Linux"} {machine?.arch??""} · {data.backend==="linux"?"Direct Linux":"Docker"}</span>
                        {machine?.compiler && <small title={machine.linux_toolchain}><code>{machine.compiler}</code></small>}
                        <span>{machine?.status??"Unregistered"} · {data.grants[name]?.slots??0} granted / {data.worker_limits[name]??0} limit · {machine?.active??0} active</span>
                        <small>{Object.entries(data.pools).filter(([,members])=>members.includes(name)).map(([pool])=>pool).join(", ")||"No pool membership"}</small>
                    </div>)}
                </div>
                <div className="hardware-title gpu-title"><h4>CUDA GPU capability</h4><span>{state==="pending" ? "Discovering devices" : state==="unavailable" ? "GPU inventory unavailable" : state==="no_devices" ? "No NVIDIA devices detected" : `${devices.length} detected ${devices.length===1?"GPU":"GPUs"}`}</span></div>
                {!!devices.length && <>
                    <p className="hardware-identities">{host.gpu.enabled ? "GPU reservations enabled · shared CPU slots" : "GPU reservations disabled"} · {host.gpu.toolkit ? `CUDA toolkit ${host.gpu.toolkit}` : "Toolkit version unavailable"}{host.nvcc && <small><code>{host.nvcc}</code></small>}{host.nsys && <small>Profiler <code>{host.nsys}</code> · {host.gpu.nsys_version??"Awaiting probe"}</small>}{host.gpu.at>0 && <small>Observed {when(host.gpu.observed_at??host.gpu.at)}{state==="unavailable" && " · last known devices"}</small>}</p>
                    <div className="table-scroll"><table aria-label={`${host.label} GPU devices`}><thead><tr><th>Device / UUID</th><th>CUDA target</th><th>VRAM used / total</th><th>GPU utilization</th><th>Driver</th><th>Reservation</th></tr></thead>
                        <tbody>{devices.map(gpu=><tr key={gpu.uuid}><th>{gpu.model}<small><code>{gpu.uuid}</code></small></th><td>{gpu.target}</td><td>{gpu.used_mib??"—"} / {gpu.memory_mib} MiB</td><td>{gpu.utilization===null?"—":`${gpu.utilization}%`}</td><td>{gpu.driver}</td><td>{data.gpu_claims?.[gpu.uuid] ? <>{data.gpu_claims[gpu.uuid].run_key}<small>{data.gpu_claims[gpu.uuid].state}</small></> : host.gpu.enabled && state==="detected" ? "Unclaimed" : "Unavailable"}</td></tr>)}</tbody></table></div>
                </>}
            </article>;
        })}
        {!data.hardware?.length && <p className="notice">No physical host inventory is available.</p>}
    </section>;
}

const actions = ["Enable","Drain","Disable","Grant slots","Change grant","Revoke grant","Add member",
                 "Detach member","Create pool","Delete pool","Remove machine","Register machine"];

function Console({token, logout}:{token:string; logout:()=>void}) {
    const [data, setData] = useState<Snapshot>();
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [pending, setPending] = useState(false);
    const [binding,setBinding] = useState("");
    const [machine,setMachine] = useState("");
    const [planId,setPlanId] = useState("");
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
            if (result.id && result.frontend) {
                setPlanId(result.id);
                setNotice("Registered cross-compilation plan "+result.id.slice(0,12));
            } else if (path==="scheduler/handover") {
                setNotice("Replaced Java scheduler · "+result.groups+" groups restored");
            } else if (path.endsWith("/pause") || path.endsWith("/resume")) {
                setNotice("Unit pause · "+result.state);
            } else if (path.startsWith("reservations")) {
                setNotice("Reservation on "+result.machine+" · "+result.state);
            } else setNotice(result.revision ? "Applied revision "+result.revision : "Job "+result.run_key+" · "+result.state);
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
    const selected = choices.includes(machine) ? machine : choices[0];
    const maxSlots = data?.worker_limits[selected] ?? 1;
    const own = data?.policies[data.actor];
    const assignments = data?.jobs.flatMap(job=>job.owner===data.actor && job.state==="running" ?
        Object.values(job.tasks).filter(t=>t.state==="running" && t.identity && t.machine &&
            t.pending_finish===undefined && (job.gpu_job ? t.gpu_uuid && !t.gpu_result : t.endpoint))
        .map(t=>({machine:t.machine,arch:job.arch,device:t.gpu_uuid?"GPU":"CPU",
            ref:{run_key:job.run_key,ticket:job.ticket,identity:t.identity}})) : []) ?? [];
    const assignment = assignments.find(item=>JSON.stringify(item.ref)===binding);
    const targets = data?.performance_hosts.filter(h=>!binding ||
        (assignment && data.machines[h]?.arch===assignment.arch)) ?? [];
    const permitted = pools.filter(([key])=>!own?.pools.length || own.pools.includes(key));
    const tasks = data?.jobs.flatMap(job=>Object.values(job.tasks)) ?? [];
    return <>
        <div className="status"><p className="eyebrow">{data ? (data.backend==="linux"?"Direct Linux":"Docker")+" · "+data.actor+" · "+data.role+" · Java "+data.scheduler.slice(0,8)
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
        {data.role==="admin" && <Hardware data={data}/>}
        {data.role==="admin" && <section className="panel">
            <details><summary>Scheduler handover</summary>
                <p>Replace the Java scheduler and restore its queue. Running units keep their current workers.</p>
                <form className="filters" onSubmit={e=>{
                    e.preventDefault();
                    void send("scheduler/handover",{scheduler:data.scheduler,reason:new FormData(e.currentTarget).get("reason")});
                }}>
                    <label>Handover reason<input required maxLength={240} name="reason"/></label>
                    <button disabled={pending||!!error}>Replace scheduler</button>
                </form>
            </details>
        </section>}
        {(!!data.performance_hosts.length || !!data.reservations.length) && <section className="panel">
            <div className="panel-head"><h2>Performance reservations</h2><span>Exclusive access across all profiles on the host</span></div>
            <p>Wait for active status before benchmarking. The scheduler pauses new assignments until release or expiry.</p>
            {data.reservation_mail_enabled && <p>Reservation updates go to the site mail outbox.</p>}
            {!!data.performance_hosts.length && <form className="filters" onSubmit={e=>{
                e.preventDefault();
                const form=new FormData(e.currentTarget);
                if (!targets.length || (binding && !assignment)) return;
                const priority = form.get("reservationPriority");
                void send("reservations",{operation:crypto.randomUUID(),reason:form.get("reason"),
                    machine:form.get("host"),
                    ...(assignment?.device==="CPU" && form.get("afterReturn")==="keep" ? {keep_after_return:true} : {}),
                    ...(assignment ? {task:assignment.ref} : priority ? {priority:Number(priority)} : {}),
                    wait_seconds:Number(form.get("wait")),duration_seconds:Number(form.get("duration"))});
            }}>
                <label>Reservation for<select value={binding} onChange={e=>setBinding(e.target.value)}>
                    <option value="">External benchmark</option>
                    {binding && !assignment && <option value={binding}>Assignment ended</option>}
                    {assignments.map(({machine,device,ref})=><option key={JSON.stringify(ref)} value={JSON.stringify(ref)}>
                        {device} · {ref.run_key} · {ref.identity} on {machine}</option>)}
                </select></label>
                <label>Performance host<select required key={binding} name="host" defaultValue={assignment?.machine}>
                    {targets.map(h=><option key={h}>{h}</option>)}
                </select></label>
                {binding ? <span>{!targets.length ? "No compatible performance host" :
                    "Uses job priority. The task stays on its assigned machine."}</span> :
                    <label>Reservation priority<input type="number" min="0" max={own?.max_priority}
                        name="reservationPriority" placeholder={String(own?.priority)}/></label>}
                {assignment?.device==="CPU" && <label>After verified CPU return<select key={binding} name="afterReturn">
                    <option value="release">Release reservation</option>
                    <option value="keep">Keep until release or expiry</option>
                </select></label>}
                <label>Wait limit (seconds)<input name="wait" required type="number" min="1" max="86400" defaultValue="300"/></label>
                <label>Duration (seconds)<input name="duration" required type="number" min="1" max="86400" defaultValue="600"/></label>
                <label>Reservation reason<input required name="reason" maxLength={240}/></label>
                <button disabled={pending||!!error||!targets.length}>Reserve host</button>
            </form>}
            {!!data.reservations.length && <div className="table-scroll"><table aria-label="Performance reservations">
                <thead><tr>{["Host and profiles","Owner","Reason","State","Deadline or end","Action"].map(h=><th key={h}>{h}</th>)}</tr></thead>
                <tbody>{data.reservations.slice().reverse().map(r=><tr key={r.operation}>
                    <th>{r.machine}<small>{r.profiles.join(", ")}</small></th><td>{r.owner}<small>Priority {r.priority??2}</small></td>
                    <td>{r.reason}{r.task && <small>{r.gpu_uuid?"GPU":"CPU"} · {r.task.run_key} · {r.task.identity} on {r.source_machine??r.machine}</small>}
                        {r.keep_after_return && !r.ended && <small>{r.inactive_since ?
                            "CPU inactive since "+when(r.inactive_since)+" · worker released" :
                            "Keep after verified CPU return"}</small>}
                        {!!r.mail_pending?.length && <small>Mail pending</small>}</td>
                    <td>{r.state}</td><td>{when(r.ended??r.expires??r.deadline)}</td>
                    <td>{!r.ended && <button disabled={pending||!!error} onClick={()=>send("reservations/"+r.operation+"/release",{})}>Release</button>}</td>
                </tr>)}</tbody>
            </table></div>}
        </section>}
        <section className="panel"><div className="panel-head"><h2>Machine capacity</h2><span>{data.platform}{data.offline_seconds>0 && " · Offline window "+data.offline_seconds+"s"}</span></div>
        <div className="table-scroll"><table><thead><tr>{["Machine",data.backend==="linux"?"Worker PIDs":"Docker containers","Pools","Status","Load sample","Free memory / disk","Granted / limit","Active","Inactive","Free","Grant expires"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{machines.map(([host,m])=>{
            const g=data.grants[host];
            const load = m.load;
            return <tr key={host}><th>{host}{data.host_authority?.[host] && <small>{data.host_claims?.[host] ? "Shared host" : "Managed host"} · {data.host_authority[host]}</small>}{data.host_claims?.[host] && <small>Owner · {data.host_claims[host]}</small>}<small>{m.os??"Linux"} · {m.arch} · CPU · {load?.transport.toUpperCase()??"Awaiting probe"}</small>{m.compiler && <small title={m.linux_toolchain}>{m.compiler}</small>}</th>
            <td>{data.backend==="linux" ? (m.processes.join(", ")||"—") : m.containers.length ? m.containers.map(id=><div key={id}><code title={id}>{id.slice(0,12)}</code></div>) : "—"}</td>
            <td>{pools.filter(([,members])=>members.includes(host)).map(([p])=>p).join(", ")||"None"}</td>
            <td className={m.status==="ready"?"ready":""}>{m.status}</td>
            <td>{load ? <>{load.idle}% CPU idle · {load.swap_used}% swap used<small>{when(load.at)}</small></> : "Unavailable"}</td>
            <td>{load ? load.memory_mib+" / "+load.disk_mib+" MiB" : "—"}</td>
            <td>{g?.slots??0} / {data.worker_limits[host]}<small>{load ? load.cores+(data.backend==="linux"?" Linux cores":" engine cores") : "No core sample"}{load?.host_cores ? " · "+load.host_cores+" host cores":""}</small></td>
            <td>{m.active}</td><td>{m.inactive}{m.paused>0 && <small>{m.paused} paused</small>}</td><td>{m.available}</td><td>{g ? g.expires ? when(g.expires) : "Permanent" : "—"}</td></tr>;
        })}</tbody></table></div>
        {data.host_claims && <p className="notice">An enabled grant requests the entire shared host. Drain every profile on that host to return it to Classic. Finish paused work and release reservations first.</p>}
        <p className="notice">{pools.map(([p,members])=>p+" ("+members.length+")").join(" · ")}. Inactive counts include paused workers and retained benchmark requests. A paused worker frees its CPU slot and keeps its user allocation. The limit is {data.capacity_percent}% of detected cores, rounded down with a minimum of one. Profiles using the same Docker engine or native Linux host share that limit. Each machine shares its grant across all pools.</p>
        </section>
        {data.role==="admin" && <section className="panel">
            <div className="panel-head"><h2>Manage capacity</h2><span>Draining lets active work finish.</span></div>
            <form className="filters" onSubmit={e=>{e.preventDefault();change(new FormData(e.currentTarget));}}>
                <label>Action<select value={action} onChange={e=>setAction(e.target.value)}>{actions.map(a=><option key={a}>{a}</option>)}</select></label>
                {!action.includes("pool") && <label>Machine<select required name="machine" value={selected??""} onChange={e=>setMachine(e.target.value)}>{choices.map(h=><option key={h}>{h}</option>)}</select></label>}
                {action==="Create pool" ? <label>New pool<input required name="pool"/></label> :
                 (action.includes("member")||action==="Delete pool") && <label>Pool<select name="pool">{pools.map(([p])=><option key={p}>{p}</option>)}</select></label>}
                {["Grant slots","Change grant"].includes(action) && <>
                    <label>Worker slots {maxSlots ? "(1 to "+maxSlots+")" : "(none available)"}<input key={action+selected+maxSlots+"-"+data.revision} required type="number" name="slots"
                        min="1" max={maxSlots} defaultValue={action==="Grant slots"?maxSlots:Math.min(data.grants[selected]?.slots??maxSlots,maxSlots)}/>
                        <small>{data.machines[selected]?.load?.cores??"Unknown"} detected cores · {data.capacity_percent}% worker limit</small></label>
                    <label>Expires locally (optional)<input type="datetime-local" name="expires"/></label></>}
                <label className="wide">Reason<input required name="reason" maxLength={240}/></label>
                <button className="primary" disabled={pending||!!error||data.applied!==data.revision}>Apply change</button>
            </form>
            <details><summary>Recent changes</summary><ol>{data.recent.map(r=><li key={r.revision}>#{r.revision} · {r.actor} · {r.route} · {r.request.reason}</li>)}</ol></details>
        </section>}
        {data.role==="admin" && <section className="panel">
            <div className="panel-head"><h2>Scheduling policies</h2><span>Priorities from 9000 take precedence over ordinary work.</span></div>
            {Object.entries(data.policies).map(([actor,p])=><details key={actor}>
                <summary>{actor} · {p.default_pool} · priority {p.priority} · up to {p.slots} concurrent units</summary>
                <form key={data.revision} className="filters" onSubmit={e=>{
                    e.preventDefault();
                    const form=new FormData(e.currentTarget);
                    const allowed=String(form.get("allowed")).split(",").map(v=>v.trim()).filter(Boolean);
                    void send("policies/"+actor,{revision:data.revision,operation:crypto.randomUUID(),reason:form.get("policyReason"),
                        default_pool:form.get("defaultPool"),pools:allowed,priority:Number(form.get("priority")),
                        max_priority:Number(form.get("max")),slots:Number(form.get("limit"))});
                }}>
                    <label>Default pool<select name="defaultPool" defaultValue={p.default_pool}>{pools.map(([k])=><option key={k}>{k}</option>)}</select></label>
                    <label>Allowed pools (comma separated, blank for all)<input name="allowed" defaultValue={p.pools.join(", ")}/></label>
                    <label>Default priority<input required type="number" min="0" max="9999" name="priority" defaultValue={p.priority}/></label>
                    <label>Maximum priority<input required type="number" min="0" max="9999" name="max" defaultValue={p.max_priority}/></label>
                    <label>Concurrent units<input required type="number" min="1" max="1024" name="limit" defaultValue={p.slots}/></label>
                    <label>Policy reason<input required name="policyReason" maxLength={240}/></label>
                    <button disabled={pending||!!error||data.applied!==data.revision}>Save policy</button>
                </form>
            </details>)}
        </section>}
        {data.role==="admin" && data.pipeline_options && !!data.pipeline_options.sources.length && !!data.pipeline_options.frontends.length &&
        <section className="panel">
            <div className="panel-head"><h2>Configure GPU cross-compilation</h2><span>Local OpenPy → workstation NVCC → execution and optional profiling</span></div>
            <form className="filters" onSubmit={e=>{e.preventDefault(); const form=new FormData(e.currentTarget);
                void send("gpu-pipelines",{source:form.get("source"),frontend:form.get("frontend"),profiler:form.get("profiler")});}}>
                <label className="wide">GPU application source<select name="source">{data.pipeline_options.sources.map(s=><option key={s.id} value={s.id}>{s.test} · {s.target} · {s.memory_mib} MiB</option>)}</select></label>
                <label className="wide">OpenPy compiler image<select name="frontend">{data.pipeline_options.frontends.map(f=><option key={f.id} value={f.id}>{f.id} · {f.revision?.slice(0,8)??f.image.slice(7,19)}</option>)}</select></label>
                <label>GPU profiler<select name="profiler">{data.pipeline_options.profilers.map(p=><option key={p} value={p}>{p==="nsys"?"Nsight Systems (CUDA trace)":"Correctness only"}</option>)}</select></label>
                <button className="primary" disabled={pending||!!error}>Register GPU pipeline</button>
            </form>
        </section>}
        <section className="panel"><div className="panel-head"><h2>Submit tests</h2><span>CPU and approved CUDA plans</span></div>
        <form className="filters" onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);
            const priority=form.get("priority");
            void send("jobs",{...(form.get("loss")==="retry" ? {retry_lost:true} : {}),
                ...(form.get("recovery")==="resume" ? {resume_unstarted:true} : {}),plan:form.get("plan"), pool:form.get("pool"), run_key:form.get("run_key"),
                              ...(priority ? {priority:Number(priority)} : {})});}}>
            {!!data.cpu_plans?.length && <label className="wide">Registered CPU plan<select value={data.cpu_plans.some(p=>p.id===planId)?planId:""} onChange={e=>setPlanId(e.target.value)}>
                <option value="">Choose a CPU compiler and test plan</option>
                {data.cpu_plans.map(p=><option key={p.id} value={p.id}>{p.compiler.split("/").pop()} · {p.units.join(", ")} · {p.test_count} tests · {p.id.slice(0,8)}</option>)}</select></label>}
            {!!data.gpu_plans?.length && <label className="wide">Registered GPU application<select value={data.gpu_plans.some(p=>p.id===planId)?planId:""} onChange={e=>setPlanId(e.target.value)}>
                <option value="">Choose an application or enter a CPU plan ID</option>
                {data.gpu_plans.map(p=><option key={p.id} value={p.id}>{p.test} · {p.requirements.target} · {p.requirements.memory_mib} MiB · {p.frontend ? "OpenPy → NVCC · "+p.frontend.profiler+" · " : ""}{p.id.slice(0,8)}</option>)}</select></label>}
            <label className="wide">Plan ID<input required pattern="[a-f0-9]{64}" name="plan" value={planId} onChange={e=>setPlanId(e.target.value)}/></label>
            {data.cpu_plans?.filter(p=>p.id===planId).map(p=><p key={p.id}>Compiler <code>{p.compiler}</code> · {p.platform} · toolchain <code>{p.toolchain.slice(0,12)}</code></p>)}
            {data.gpu_plans?.filter(p=>p.id===planId).map(p=><p key={p.id}>Requires one {p.requirements.target} GPU, at least {p.requirements.memory_mib} MiB VRAM and one native CPU slot. Deadline {p.requirements.timeout_seconds}s. {p.frontend && <span>Local OpenPy image <code>{p.frontend.revision?.slice(0,12)??p.frontend.image.slice(7,19)}</code> · remote NVCC · {p.frontend.profiler==="nsys"?"Nsight Systems":"Correctness only"}</span>}</p>)}
            <label>Pool<select key={own?.default_pool} name="pool" defaultValue={own?.default_pool}>{permitted.map(([p])=><option key={p}>{p}</option>)}</select></label>
            <label>Priority (up to {own?.max_priority})<input type="number" name="priority" min="0" max={own?.max_priority} placeholder={String(own?.priority)}/></label>
            {!data.gpu_plans?.some(p=>p.id===planId) && <label>On controller restart<select name="recovery">
                <option value="manual">Retry manually</option>
                <option value="resume">Restore unstarted CPU units</option>
            </select></label>}
            {!data.gpu_plans?.some(p=>p.id===planId) && <label>On confirmed worker loss<select name="loss">
                <option value="manual">Retry manually</option>
                <option value="retry">Retry repeat-safe units · up to 3 attempts</option>
            </select></label>}
            <label>Run key<input required maxLength={64} name="run_key"/></label>
            <button className="primary" disabled={pending||!!error}>Queue plan</button>
        </form>
        {!data.jobs.length && <p className="notice">No submissions yet.</p>}
        {data.jobs.slice().reverse().map(job=><div id={"job-"+job.run_key} key={job.run_key} className="detail-body">
            <div className="status"><h3>{job.run_key} · {job.owner} · {job.pool} · {job.arch} · {job.gpu_job ? "GPU" : "CPU"} · priority {job.priority??2} · {job.state}</h3>
            {job.resume_unstarted && <span>Restore unstarted units · {job.queue_restores??0} queue restorations</span>}
            {job.retry_lost && <span>Retry confirmed losses · attempt {job.attempt??1} of 3</span>}
            {job.retry_error && <span role="alert">Automatic retry stopped · {job.retry_error}</span>}
            {!job.cancel_requested && (job.retry_pending || (job.state==="unknown" && (job.resume_pending || job.retry_lost))) &&
                <button disabled={pending} onClick={()=>void send("jobs/"+job.run_key+"/cancel",{})}>Cancel queued recovery</button>}
            {job.retry_of && <span>Retry of {job.retry_of}</span>}
            {job.retry_key && <span>Retried as {job.retry_key}</span>}
            {job.state==="incomplete" && !job.retry_pending && !job.retry_key && (job.attempt??1)<3 && Object.values(job.tasks).some(t=>t.retryable) &&
                <button disabled={pending} onClick={()=>{if(confirm("Retry only lost units from "+job.run_key+"?"))
                    void send("jobs/"+job.run_key+"/retry",{run_key:crypto.randomUUID()});}}>Retry lost units</button>}
            {data.role==="admin" && !job.gpu_job && !job.retry_key && !job.retry_pending && ["incomplete","unknown"].includes(job.state) &&
                <button disabled={pending} onClick={()=>void send("jobs/"+job.run_key+"/reconcile",{})}>Reconcile</button>}
            {(["running","queued"].includes(job.state) || (job.gpu_job && job.state==="unknown")) && <button disabled={pending} onClick={()=>{if(confirm("Cancel "+job.run_key+"?")) void send("jobs/"+job.run_key+"/cancel",{});}}>Cancel job</button>}</div>
            {data.campaigns[job.run_key] && <CampaignStatus campaign={data.campaigns[job.run_key]}/>}
            {job.requirements?.device_type==="cpu" && job.requirements.compiler && <p>Compiler <code>{job.requirements.compiler}</code></p>}
            {job.frontend && <p>OpenPy frontend · {job.frontend.state} · {job.frontend.revision?.slice(0,12)??job.frontend.image.slice(7,19)}
                {job.frontend.cuda_sha256 && <> · CUDA <code>{job.frontend.cuda_sha256.slice(0,12)}</code></>} · NVCC · {job.frontend.profiler}</p>}
            {job.queue_reason && <p>{job.queue_reason}</p>}
            {job.gpu_job && job.state==="unknown" && <p>Reconnecting to the original GPU reservation.</p>}
            <ul>{Object.values(job.tasks).map(t=><li key={t.unit}>{t.unit} · {t.machine??"Waiting for placement"}
                {t.endpoint?.process && <span title={t.endpoint.process}> · Linux PID <code>{t.endpoint.worker_pid}</code></span>}
                {t.endpoint?.container && <span title={t.endpoint.container}> · Docker <code>{t.endpoint.container.slice(0,12)}</code></span>}
                {t.gpu_uuid && <span title={t.gpu_uuid}> · GPU <code>{t.gpu_uuid.slice(0,17)}</code></span>}
                {" · "}{t.state} {t.attempts?.map(a=>a.tag).join(", ")}
                {t.error && <span> · {t.error}</span>}
                {t.transfer_sha256 && <span title={t.transfer_sha256}> · Evidence verified </span>}
                {t.run_id && <a href={"/?run="+t.run_id}>Results</a>}
                {!job.gpu_job && !data.offline_seconds && (t.case_count??0)>1 &&
                    <PauseControl job={job} task={t} pending={pending} send={send}/>}</li>)}</ul>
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
