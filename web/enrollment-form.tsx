import {useEffect, useRef, useState} from "react";
import type {FormEvent} from "react";
import {adoptionRequest, plans} from "./adoption-review";

type Registration = {units: string[]; options: string[]};
type Mode = "run" | "compile" | "diagnostic";
type Upload = {name: string; content_base64: string};

const modes = [
    ["run", "Compile and run", "Check the exit status and optionally compare output."],
    ["compile", "Compile only", "Check compilation without linking or running."],
    ["diagnostic", "Check diagnostics", "Expect a compiler rejection and optionally compare diagnostics."],
] as const;

// Case-sensitive EXT_TO_FE defaults from cti.native_catalog.OPEN64_DEFAULTS.
const compilerInput = /\.(?:c|i|C|cc|cxx|cpp|f|f90|F|F90|i90|for|FOR|s)$/;

async function upload(file: File): Promise<Upload> {
    if (file.size > 128 * 1024) throw new Error(file.name + " exceeds the 128 KiB review limit.");
    // Keep binary masters, line endings and empty files intact.
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (const byte of bytes) binary += String.fromCharCode(byte);
    return {name: file.name, content_base64: btoa(binary)};
}

function FilePicker({name, label, help, required, multiple = true, onChoose}: {
    name: string; label: string; help: string; required?: boolean; multiple?: boolean;
    onChoose?: (files: File[]) => void;
}) {
    const input = useRef<HTMLInputElement>(null);
    const [files, setFiles] = useState<File[]>([]);
    return <div className="enroll-field">
        <label htmlFor={"enroll-" + name}>{label}</label>
        <div className="enroll-files">
            <input ref={input} id={"enroll-" + name} name={name} type="file" multiple={multiple} required={required}
                aria-describedby={name + "-help"} onChange={event => {
                    const selected = Array.from(event.target.files ?? []);
                    setFiles(selected);
                    onChoose?.(selected);
                }}/>
            {files.length > 0 && <button type="button" aria-label={"Clear " + label} onClick={() => {
                input.current!.value = "";
                input.current!.dispatchEvent(new Event("change", {bubbles: true}));
            }}>Clear</button>}
        </div>
        {files.length > 1 && <small>{files.map(file => file.name).join(", ")}</small>}
        <small id={name + "-help"}>{help}</small>
    </div>;
}

export function EnrollmentForm({busy, onPreview, onEdit}: {
    busy: boolean; onPreview: (body: object) => void; onEdit: () => void;
}) {
    const [registry, setRegistry] = useState<Registration>();
    const [descriptions, setDescriptions] = useState<Record<string, string>>({});
    const [lookupError, setLookupError] = useState("");
    const [error, setError] = useState("");
    const [reading, setReading] = useState(false);
    const [mode, setMode] = useState<Mode>("run");
    const [sources, setSources] = useState<File[]>([]);
    const [primary, setPrimary] = useState(0);
    const [rows, setRows] = useState<{id: number; key: string}[]>([]);
    const next = useRef(0);
    const stem = sources[primary]?.name.replace(/\.[^.]+$/, "") || "hello";

    useEffect(() => {
        adoptionRequest<Registration>(plans + "/units").then(setRegistry)
            .catch(() => setLookupError("Unit suggestions and option choices are unavailable. Enter the unit path manually."));
        fetch("/v1/registries/options").then(response => response.json()).then(({data}) => {
            const entries: {key: string; description: string}[] = data.entries;
            setDescriptions(Object.fromEntries(entries.map(entry => [entry.key, entry.description])));
        }).catch(() => { /* The allowed option names still work without help text. */ });
    }, []);

    function edit() {
        setError("");
        onEdit();
    }

    async function preview(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (reading || busy) return;
        const data = new FormData(event.currentTarget);
        const text = (key: string) => String(data.get(key) ?? "").trim();
        const files = (key: string) => data.getAll(key).filter((item): item is File => item instanceof File && !!item.name);
        const ordered = [...sources];
        if (primary < 0) {
            setError("Include a compiler source file or a .list together with its sources.");
            return;
        }
        if (primary > 0) ordered.unshift(...ordered.splice(primary, 1));
        const outputs = mode === "run" ? files("outputs") : [];
        const diagnostics = mode === "diagnostic" ? files("diagnostics") : [];
        const [config] = files("config");
        if (ordered.length + outputs.length + diagnostics.length + (config ? 1 : 0) > 32) {
            setError("One review can change at most 32 files, including generated settings.");
            return;
        }
        setError("");
        setReading(true);
        try {
            onPreview({
                unit: text("unit"), mode,
                sources: await Promise.all(ordered.map(upload)),
                outputs: await Promise.all(outputs.map(upload)),
                diagnostics: await Promise.all(diagnostics.map(upload)),
                config: config ? await upload(config) : null,
                options: Object.fromEntries(rows.map(row => [row.key, data.get("value-" + row.id)])),
                author: text("author"), email: text("email"), comment: text("comment"),
            });
        } catch (problem) {
            setError((problem as Error).message);
        } finally {
            setReading(false);
        }
    }

    return <form className="panel enroll" aria-labelledby="enroll-heading" onChange={edit} onSubmit={preview}>
        <div className="enroll-heading">
            <h2 id="enroll-heading">Add regression test</h2>
            <p>Choose a Git unit and the files for one test. Preview the changes before staging.</p>
        </div>
        <fieldset disabled={busy || reading}>
            <div className="enroll-pair">
                <div className="enroll-field">
                    <label htmlFor="enroll-unit">Unit</label>
                    <input id="enroll-unit" name="unit" list="enroll-units" placeholder="Regression/Hello"
                        aria-describedby="unit-help" required maxLength={200} autoComplete="off" spellCheck={false}/>
                    <datalist id="enroll-units">
                        {registry?.units.map(unit => <option key={unit} value={unit}/>)}
                    </datalist>
                    <small id="unit-help">Choose an existing unit or type a new path under an existing group.</small>
                    {lookupError && <small role="alert">{lookupError}</small>}
                </div>
                <div className="enroll-field">
                    <FilePicker name="sources" label="Source files" required
                        help={mode === "diagnostic" ? "Choose a single source. Each file can be up to 128 KiB."
                            : "Select the source and any companion files together. Up to 128 KiB each."}
                        onChoose={files => {
                            setSources(files);
                            const list = files.findIndex(file => file.name.endsWith(".list"));
                            setPrimary(list >= 0 ? list : files.findIndex(file => compilerInput.test(file.name)));
                        }}/>
                    {sources.length > 1 && primary >= 0 && !sources[primary].name.endsWith(".list") && <>
                        <label htmlFor="enroll-primary">Primary source</label>
                        <select id="enroll-primary" value={primary} onChange={event => setPrimary(Number(event.target.value))}>
                            {sources.map((file, index) => compilerInput.test(file.name) &&
                                <option key={index} value={index}>{file.name}</option>)}
                        </select>
                    </>}
                </div>
            </div>
            <fieldset className="enroll-mode">
                <legend>Test mode</legend>
                <div>
                    {modes.map(([value, title, hint]) => <label key={value}>
                        <input type="radio" name="mode" value={value} aria-label={title}
                            checked={mode === value} onChange={() => setMode(value)}/>
                        <span>{title}<small>{hint}</small></span>
                    </label>)}
                </div>
            </fieldset>
            <div hidden={mode !== "run"}>
                <FilePicker name="outputs" label="Output masters"
                    help={`Optional. Choose raw output such as ${stem}.out. Padding is off by default. Leave empty to check only the exit status.`}/>
            </div>
            <div hidden={mode !== "diagnostic"}>
                <FilePicker name="diagnostics" label="Diagnostic masters" multiple={false}
                    help={`To compare ${stem}.err, register the reviewed diagnostic baseline in regression-suite.json. Leave this field empty to check only the compiler rejection.`}/>
            </div>
            <details>
                <summary>Test settings</summary>
                <FilePicker name="config" label="Test configuration (tmconfig)" multiple={false}
                    help="Optional. Supply literal test settings or choose individual options below."/>
                {rows.map(({id, key}, index) => <div className="enroll-option" key={id}>
                    <label>Option {index + 1}
                        <select value={key} required onChange={event => setRows(rows.map(row =>
                            row.id === id ? {...row, key: event.target.value} : row))}>
                            <option value="">Choose an option</option>
                            {registry?.options.map(option => <option key={option}
                                disabled={rows.some(row => row.id !== id && row.key === option)}>{option}</option>)}
                        </select>
                    </label>
                    <label>Value {index + 1}<input name={"value-" + id} spellCheck={false}/></label>
                    <button type="button" aria-label={"Remove option " + (index + 1)} onClick={() => {
                        setRows(rows.filter(row => row.id !== id));
                        edit();
                    }}>Remove</button>
                    {descriptions[key] && <small>{descriptions[key]}</small>}
                </div>)}
                <button type="button" disabled={!registry || rows.length >= registry.options.length} onClick={() => {
                    setRows([...rows, {id: next.current++, key: ""}]);
                    edit();
                }}>Add option</button>
            </details>
            <details>
                <summary>Author and comment</summary>
                <div className="enroll-pair">
                    <label>Author<input name="author" maxLength={200}/></label>
                    <label>Email<input name="email" type="email" maxLength={200}/></label>
                </div>
                <label>Comment<textarea name="comment" rows={2} maxLength={2000}/></label>
                <small>Optional review information. OpenCTI sends no email.</small>
            </details>
            {error && <p role="alert">{error}</p>}
            <div className="enroll-footer">
                <button type="submit">{reading ? "Reading files…" : "Preview changes"}</button>
                <small>For Classic-only options or repository check-in, use your configured Classic site.</small>
            </div>
        </fieldset>
    </form>;
}
