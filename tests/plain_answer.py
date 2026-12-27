"""An answer as a reader understands it: the forms of kicad_mcp/compact.py written out again. On purpose not the server's code:
what this can't undo, a client can't read either."""
import json
import re


def _rows(t: dict) -> list | dict:
    def row(cells, more=()):
        cells = cells if isinstance(cells, list) and (len(t["columns"]) != 1 or cells and len(cells) == 1) else [cells]
        out = {**t.get("same", {}), **t.get("usual", {}), **dict(more)}
        for name, v in zip(t["columns"], cells):
            out.update(v) if name == "..." else out.__setitem__(name, v)
        whole = {}
        for k, v in out.items():
            if v is None:
                continue
            if "." in k:
                a, b = k.split(".", 1)
                whole.setdefault(a, {})[b] = plain(v)
            else:
                whole[k] = plain(v)
        return whole
    out, named = [], {}
    for g in t.get("groups", [t]):
        shared = [(k, v) for k, v in g.items() if k != "rows"] if g is not t else []
        if isinstance(g["rows"], dict):
            named |= {k: row(r, shared) for k, r in g["rows"].items()}
        else:
            out += [row(r, shared) for r in g["rows"]]
    return named or out


def plain(node):
    """The answer with every short form written out. A null in a row is a field that it hasn't."""
    if isinstance(node, dict):
        if "columns" in node and ("rows" in node) != ("groups" in node) and set(node) <= {"same", "usual", "columns", "rows", "groups", "more"}:
            rows = _rows(node)
            return rows if isinstance(rows, dict) else rows + ([node["more"]] if "more" in node else [])
        if set(node) == {"pairs"}:
            return [[a, b] for a, bs in node["pairs"].items() for b in bs]
        return {k: plain(v) for k, v in node.items()}
    if not isinstance(node, list):
        return node
    out = []
    for v in node:
        if isinstance(v, dict) and "text" in v and set(v) <= {"text", "values", "times"} and ("values" in v or "times" in v):
            parts = v["text"].split("{}")
            for vals in v["values"] if "values" in v else [[]] * v["times"]:
                vals = vals if isinstance(vals, list) else [vals]
                assert len(vals) == len(parts) - 1, v
                out.append("".join(p + (str(x) if x is not None else "") for p, x in zip(parts, [*vals, None])))
        else:
            out.append(plain(v))
    return out


def same(node):
    """What `plain` may change in a value: numbers to 6 places, nulls left out."""
    if isinstance(node, dict):
        return {k: same(v) for k, v in node.items() if v is not None}
    if isinstance(node, list):
        return [same(v) for v in node]
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        return (round(node, 6) if abs(node) >= 1 else float(f"{node:.6g}")) + 0.0
    return node


def sorted_lists(node):
    """The value without the order of its lists."""
    if isinstance(node, dict):
        return {k: sorted_lists(v) for k, v in node.items()}
    return sorted((sorted_lists(v) for v in node), key=lambda v: json.dumps(v, sort_keys=True)) if isinstance(node, list) else node


def complete(sent, read):
    """All that an answer says, with every list that its `cut` names read back: read(id=..., path=..., offset=...) is a call of
    read_answer. Nothing but the answer's own words says what to read."""
    if not isinstance(sent, dict) or "cut" not in sent:
        return plain(sent)
    cut = sent["cut"]
    key = re.search(r"read_answer\(id='(\w+)'", cut["rest"])[1]
    out = plain({k: v for k, v in sent.items() if k != "cut"})
    paths = {p.split("[*]")[0] for p in cut["shown"]}
    if "also_cut" in cut:                       # more than it names: each member on its own
        top = "value" if isinstance(out, dict) and isinstance(out.get("value"), dict) else ""
        paths |= {f"{top}[{json.dumps(k)}]" for k in (out[top] if top else out)}
    if isinstance(cut["shown"].get("items"), dict) and "without" in cut["shown"]["items"]:       # fields of the answer itself
        paths = paths - {"items", ""} | {f"[{json.dumps(k)}]" for k in cut["shown"]["items"]["without"]}
    if "" in paths or "items" in paths and set(sent) == {"count", "cut", "items"}:
        return _all_of(key, "", read)
    if isinstance(sent.get("value"), dict) and "columns" in sent["value"] and all(len(_steps(p)) == 2 for p in paths):
        # a table of the tool's own making: its rows, then the table
        return {**out, "value": plain(sent["value"] | {_steps(p)[1]: _all_of(key, p, read) for p in paths})}
    for path in sorted(paths, key=len):
        if any(path != p and path.startswith((p + ".", p + "[")) for p in paths):
            continue                    # inside another one, which is read whole
        first, *steps = _steps(path)
        if steps and isinstance(sent.get(first), dict) and "columns" in sent[first]:
            path, steps = first, []             # inside a table: all of it
        node = out
        for step in [first, *steps][:-1]:
            node = node[step]
        node[[first, *steps][-1]] = _all_of(key, path, read)
    return out


def _steps(path: str) -> list:
    steps = re.findall(r'\["(?:[^"\\]|\\.)*"\]|\[\d+\]|[^.\[\]"]+', path)
    return [json.loads(t)[0] if t[0] == "[" else t for t in steps]


def _all_of(key: str, path: str, read):
    got, at = None, 0
    while at is not None:
        sent = read(id=key, path=path, offset=at)
        if "value" in sent or "text" in sent:
            page = complete(sent, read)
            if "value" in page:
                return page["value"]
            got = (got or "") + page["text"]
        else:
            page = plain(sent)
            assert page["offset"] == at and page["shown"] == len(page["items"]) and page.get("next_offset", at + 1) > at
            if "cut" in sent:                   # one row that is longer than an answer: its long parts, each by its own path
                assert page["shown"] == 1
                inside = {p.split("[*]", 1)[1].split("[*]")[0] for p in sent["cut"]["shown"]}
                name = page["items"][0].pop("key", None) if page.get("map") else None
                row = f"{path}[{at}]" if name is None else f"{path}[{json.dumps(name)}]"
                if "" in inside or "also_cut" in sent["cut"]:
                    page["items"][0] = _all_of(key, row, read)
                else:
                    for part in inside:
                        if name is not None and set(page["items"][0]) == {"value"}:
                            part = part.removeprefix(".value")          # a map's plain value, which only a page calls so
                            if not part:
                                page["items"][0]["value"] = _all_of(key, row, read)
                                continue
                        *up, last = _steps(part)
                        node = page["items"][0]
                        for step in up:
                            node = node[step]
                        node[last] = _all_of(key, row + part, read)
                if name is not None:
                    page["items"][0]["key"] = name
            got = (got or []) + page["items"]
        at = page.get("next_offset")
    if isinstance(got, list) and page.get("map"):
        return {r["key"]: r["value"] if set(r) == {"key", "value"} else {k: v for k, v in r.items() if k != "key"} for r in got}
    return got
