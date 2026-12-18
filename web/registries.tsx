import {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

// Keep server-rendered reference tables, anchor links and print access usable
// even on sites where the browser cannot load the interactive controls.
function Search() {
    const [query, setQuery] = useState("");
    const [total, setTotal] = useState(0);
    useEffect(() => {
        const needle = query.trim().toLowerCase();
        let matched = 0;
        document.querySelectorAll<HTMLTableRowElement>(".registry-table tbody tr").forEach(row => {
            row.hidden = !Array.from(row.cells).some(cell => cell.textContent?.toLowerCase().includes(needle));
            if (!row.hidden) matched++;
        });
        setTotal(matched);
    }, [query]);
    return <div className="panel-head">
        <label className="field">Find options or results
            <input type="search" value={query} onChange={event => setQuery(event.target.value)}
                placeholder="Name, label or property"/>
        </label>
        <span role="status">{total} matching definitions</span>
        <button type="button" onClick={() => setQuery("")} disabled={!query}>Show all</button>
    </div>;
}
createRoot(document.getElementById("registry-controls")!).render(<Search/>);
