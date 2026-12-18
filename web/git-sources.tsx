import {useEffect, useState} from "react";
import {adoptionRequest} from "./adoption-review";

type Repository = {name: string; fetch: boolean};
type Directory = {revision: string; entries: {name: string; directory: boolean}[]};
type Preview = {revision: string; tests: string[]; files: number; bytes: number; id: string};
type Enrollment = {id: string; count: number; first: string};
type Registered = Record<string, {repository: string; revision: string; review: string}>;
const api = <T,>(operation: string, body: object) => adoptionRequest<T>("/v1/repositories/" + operation, body);

function GitPicker() {
    const [repositories, setRepositories] = useState<Repository[]>([]);
    const [registered, setRegistered] = useState<Registered>({});
    const [repository, setRepository] = useState("");
    const [refs, setRefs] = useState<string[]>([]);
    const [ref, setRef] = useState("HEAD");
    const [folder, setFolder] = useState("");
    const [tree, setTree] = useState<Directory>();
    const [path, setPath] = useState("");
    const [destination, setDestination] = useState("");
    const [review, setReview] = useState<Preview>();
    const [chosen, setChosen] = useState(new Set<string>());
    const [filter, setFilter] = useState("");
    const [result, setResult] = useState<Enrollment>();
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");

    function reset() {
        setReview(undefined);
        setResult(undefined);
        setError("");
        setFilter("");
    }

    async function run(action: () => Promise<void>) {
        setBusy(true);
        setError("");
        try { await action(); }
        catch (issue) { setError((issue as Error).message); }
        finally { setBusy(false); }
    }

    async function browse(name: string, revision: string, dir: string) {
        reset();
        setFolder(dir);
        setPath(dir);
        setTree(undefined);
        setTree(await api<Directory>("browse", {repository: name, ref: revision, path: dir}));
    }

    async function changeRepository(name: string, fetch = false) {
        reset();
        setRepository(name);
        setDestination("");
        setTree(undefined);
        setRefs([]);
        setRef("HEAD");
        const data = await api<{refs: string[]}>(fetch ? "fetch" : "refs", {repository: name});
        setRefs(data.refs);
        await browse(name, "HEAD", "");
    }

    useEffect(() => {
        void run(async () => {
            const data = await api<{repositories: Repository[]; enrolled: Registered}>("list", {});
            setRepositories(data.repositories);
            setRegistered(data.enrolled);
            await changeRepository(data.repositories[0].name);
        });
    }, []);

    const controls = {repository, ref, path, revision: tree?.revision, destination};
    const visible = review?.tests.filter(name => name.toLowerCase().includes(filter.toLowerCase())) ?? [];
    function select(tests: string[], value: boolean) {
        const next = new Set(chosen);
        for (const test of tests) value ? next.add(test) : next.delete(test);
        setChosen(next);
    }
    function discover() {
        reset();
        void run(async () => {
            const preview = await api<Preview>("preview", controls);
            setReview(preview);
            setChosen(new Set(preview.tests));
        });
    }
    function enroll() {
        if (!review) return;
        void run(async () => {
            const saved = await api<Enrollment>("enroll", {id: review.id, tests: [...chosen]});
            setResult(saved);
            const next = {...registered};
            chosen.forEach(test => next[test] = {repository, revision: review.revision, review: review.id});
            setRegistered(next);
        });
    }
    return <>
        <p>Choose a test, suite or benchmark at a specific Git revision. Enrollment saves a private snapshot.
            It never runs tests or pushes changes.</p>
        <fieldset disabled={busy}>
            <div className="enroll-pair">
                <label>Repository<select value={repository} onChange={e => void run(() => changeRepository(e.target.value))}>
                    {repositories.map(repo => <option key={repo.name}>{repo.name}</option>)}
                </select></label>
                <label>Branch, tag or commit<input list="git-refs" value={ref}
                    onChange={e => {reset(); setRef(e.target.value); setTree(undefined);}}/></label>
                <datalist id="git-refs">{refs.map(name => <option key={name} value={name}/>)}</datalist>
            </div>
            <div className="adoption-actions">
                <button type="button" onClick={() => void run(() => browse(repository, ref, ""))}>Browse revision</button>
                {repositories.find(r => r.name === repository)?.fetch &&
                    <button type="button" onClick={() => void run(() => changeRepository(repository, true))}>Fetch origin</button>}
            </div>
            {tree && <>
                <p>Commit <code>{tree.revision}</code></p>
                <strong>/{folder}</strong>
                <div className="git-tree">
                    {folder && <button type="button" onClick={() => void run(() =>
                        browse(repository, ref, folder.split("/").slice(0,-1).join("/")))}>↑ Parent directory</button>}
                    {tree.entries.slice(0, 150).map(entry => {
                        const value = [folder, entry.name].filter(Boolean).join("/");
                        return <button type="button" key={entry.name} onClick={() => entry.directory
                            ? void run(() => browse(repository, ref, value))
                            : (reset(), setPath(value))}>{entry.name}{entry.directory && "/"}</button>;
                    })}
                </div>
                {tree.entries.length > 150 && <small>Showing 150 entries. Enter any tracked path below.</small>}
                <div className="enroll-pair">
                    <label>Source path<input placeholder="cti_groups/Perf" value={path}
                        onChange={e => {reset(); setPath(e.target.value);}}/>
                        <small>Select a CTI subtree, a file, or an external directory.</small></label>
                    <label>External destination (optional)<input value={destination} placeholder="Perf/MyBenchmark"
                        onChange={e => {reset(); setDestination(e.target.value);}}/>
                        <small>For external sources, enter a unit under Regression, Applications, ScriptSuites or Perf.
                            Leave blank for a CTI tree or DSL packet.</small></label>
                </div>
                <button type="button" onClick={discover}>Discover tests</button>
            </>}
            {review && !result && <>
                <h3>Review Git enrollment</h3>
                <p>{review.files.toLocaleString()} files · {review.bytes.toLocaleString()} bytes · {chosen.size} of {review.tests.length} tests selected</p>
                <label>Filter discovered tests<input type="search" value={filter} onChange={e => setFilter(e.target.value)}/></label>
                <div className="adoption-actions">
                    <button type="button" onClick={() => select(visible,true)}>Select matching</button>
                    <button type="button" onClick={() => setChosen(new Set())}>Clear selection</button>
                </div>
                <div className="git-tree">{visible.slice(0,200).map(test => <label key={test}>
                    <input type="checkbox" checked={chosen.has(test)} onChange={e => select([test], e.target.checked)}/>
                    <span>{test}{registered[test] && <small>Previously enrolled at {registered[test].revision.slice(0,12)}</small>}</span>
                </label>)}</div>
                {visible.length > 200 && <small>Showing the first 200 matches. Selection applies across the full list.</small>}
                <p>Enrolling updates the active revision for selected tests. Existing runs and saved failures keep their original inputs.</p>
                <div className="enroll-footer"><button type="button" disabled={!chosen.size} onClick={enroll}>Enroll selected tests</button></div>
            </>}
        </fieldset>
        {result && <div role="status"><h3>Enrolled {result.count} {result.count === 1 ? "test" : "tests"}</h3>
            <p>Source review <code>{result.id}</code></p>
            <p>Use this ID with <code>--source-review</code> to register a worker plan. Tests stay visible while waiting for a worker.</p>
            <a href={"/all-tests?q=" + encodeURIComponent(result.first)}>All tests</a>{" · "}
            <a href={"/launch?" + new URLSearchParams({test: result.first, source_review: result.id})}>Submit tests</a></div>}
        {busy && <p role="status">Reading Git enrollment…</p>}
        {error && <p role="alert">{error}</p>}
        <details><summary>Registered sources ({Object.keys(registered).length} tests)</summary>
            <div className="git-tree">{Array.from(new Set(Object.values(registered).map(
                item => item.repository + " · " + item.revision.slice(0,12) + " · " + item.review)))
                .map(text => <code key={text}>{text}</code>)}</div></details>
    </>;
}

export function GitSources() {
    const [opened, setOpened] = useState(false);
    return <details className="panel enroll git-sources" onToggle={event => {
        if (event.currentTarget.open) setOpened(true);
    }}>
        <summary>From Git · add a test, suite or benchmark</summary>
        {opened && <GitPicker/>}
    </details>;
}
