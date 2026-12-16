"""Style mixes (BV4): which style a lot gets, from a mix at one of four levels.

A mix spec is a list of entries {"style", "weight" (default 1), "override" (optional)}, or a dict {"styles": [entries], "choice", "keep", "seed"}, or the
text "a:0.7,b:0.3" (see parse_text), or "inherit". The file key `mixes` is {"city": spec, "zone": {id: spec}, "block": {id: spec}, "lot": {id: spec}}.
A lot reads its most specific level that names a mix other than "inherit": its own `mix` or `style` field (folded into `mixes.lot`), `mixes.lot`,
`mixes.block` for its `block`, `mixes.zone` for its `zone` (the zone of its street), then `mixes.city`, then the default (every style of the library,
equal weights). A lot that names its own `style` has a lot-level mix of that one style. It is not immune: if that style refuses the lot, the fallback
rule below gives the lot another style, and the building says so in `style_refused`.

choice "hash" (default): a draw from (lot id, mix seed), so no other lot changes the style of a lot.
choice "stratified": the lots of one block that read the same mix are ranked by their hash and share the weights by rank, so a block follows the
  weights to within one lot. The ranks of a block are shifted by a draw from the block (rank (r + u) / n), so blocks of 1 to 3 lots do not all take the same
  styles: the error averages out over the blocks. A lot added to the block can move the rank of the others in that block.
keep {"eave": metres} or {"storeys": n}: the lots of one block keep their street volume within that band of one reference value of the block. The
  reference is drawn from (block id, mix seed) over the heights that the mix itself gives, so a row of mixed heights has a common eave.
A style may refuse a lot: its key `refuse` is {"minAreaM2", "minFrontM", "modes": [refused explicit modes], "fallback": [style names]}. The next style
  is the first of the fallback list, then the other styles of the mix by weight, that does not refuse. A style that the mix names with weight 0 is never
  taken this way. Duplicate style names in one mix, and weights that are not finite, are refused.
"""
import math

from . import data
from .geom import area, dist, edges

LEVELS = ("lot", "block", "zone", "city", "default")  # most specific first


def parse_text(text):
    """'a:0.7,b:0.3' or 'a;choice=stratified;keep=eave:3;seed=7' or 'inherit' as a spec. Options follow the styles after ';'."""
    head, *opts = text.split(";")
    if head.strip() == "inherit":
        return "inherit"
    out = {"styles": []}
    for part in head.split(","):
        n, _, w = part.strip().partition(":")
        out["styles"].append({"style": n, "weight": float(w) if w else 1.0})
    for o in opts:
        k, _, v = o.partition("=")
        if k == "keep":
            m, _, x = v.partition(":")
            out["keep"] = {m: float(x)}
        elif k == "seed":
            out["seed"] = int(v)
        elif k == "choice":
            out["choice"] = v
        else:
            raise ValueError("mix option %r: use choice, keep or seed" % k)
    return out


def spec(x):
    """The checked form {"styles": [{style, weight, override?}], "choice", "keep", "seed"} of a spec, or None for inherit. Raises ValueError or KeyError."""
    if isinstance(x, str):
        x = parse_text(x)
    if x is None or x == "inherit":
        return None
    if isinstance(x, list):
        x = {"styles": x}
    ents = [{"style": e, "weight": 1.0} if isinstance(e, str) else dict(e) for e in x["styles"]]
    names = [e["style"] for e in ents]
    if len(set(names)) != len(names):
        raise ValueError("a mix names a style twice: %s" % sorted({n for n in names if names.count(n) > 1}))
    for e in ents:
        style = data.load("style", e["style"])  # KeyError for an unknown style
        e["weight"] = float(e.get("weight", 1.0))
        if not math.isfinite(e["weight"]) or e["weight"] < 0:
            raise ValueError("weight of %s is %s: it must be a finite number, 0 or more" % (e["style"], e["weight"]))
        data.merge(style, e.get("override"))  # ValueError for a bad override key
    if sum(e["weight"] for e in ents) <= 0:
        raise ValueError("a mix needs a weight above 0")
    if x.get("choice", "hash") not in ("hash", "stratified"):
        raise ValueError("choice is hash or stratified")
    keep = x.get("keep")
    if keep and (len(keep) != 1 or next(iter(keep)) not in ("eave", "storeys") or next(iter(keep.values())) < 0):
        raise ValueError("keep is {\"eave\": metres} or {\"storeys\": count}")
    return {"styles": ents, "choice": x.get("choice", "hash"), "keep": keep, "seed": x.get("seed")}


def normalise(mixes, lots=()):
    """The `mixes` of a file as checked specs {"city": spec or None, "zone": {id: spec}, "block": {...}, "lot": {...}}. A level that says inherit is
    dropped. The own `mix` or `style` of a lot goes into "lot" (it wins over a "lot" entry of the same id)."""
    out = {"city": spec((mixes or {}).get("city"))}
    for lv in ("zone", "block", "lot"):
        out[lv] = {k: s for k, v in ((mixes or {}).get(lv) or {}).items() if (s := spec(v))}
    for l in lots:
        own = spec(l["mix"]) if l.get("mix") is not None else spec([{"style": l["style"]}]) if l.get("style") else None
        if own:
            out["lot"][l["id"]] = own
    return out


def default():
    return spec([{"style": n} for n in data.names("style")])


def source(lot, mixes):
    """(level, key, spec) that a lot reads: its most specific level that names a mix."""
    for lv in ("lot", "block", "zone"):
        key = lot["id"] if lv == "lot" else lot.get(lv)
        if key is not None and mixes[lv].get(key):
            return lv, key, mixes[lv][key]
    return ("city", None, mixes["city"]) if mixes["city"] else ("default", None, default())


def spec_of(level, key, mixes):
    return (mixes[level].get(key) if level in ("lot", "block", "zone") else mixes["city"]) or default()


def eave(style, system, n):
    """The height of n storeys, as mass._stack gives it."""
    table = {e["n"]: e["hM"] for e in system.get("storeyHeightsM", [])}
    return sum(table.get(i, style["storeyHeightM"]) for i in range(1, n + 1))


def street_options(style, override):
    """{storeys: weight} of the volume nearest the street: the first volume of the layout."""
    v = data.merge(style, override)["volumeTopology"]["volumes"][0]
    return {int(k): w for k, w in (v.get("storeysOptions") or {str(v["storeys"]): 1}).items() if w > 0}


def refusal(style, lot, mode):
    """Why a style refuses a lot, or None."""
    r = style.get("refuse") or {}
    a = area(lot["polygon"])
    front = sum(dist(*e) for e, role in zip(edges(lot["polygon"]), lot["roles"]) if role == "front")
    if a < r.get("minAreaM2", 0):
        return "lot area %.0f m2 is under %g m2" % (a, r["minAreaM2"])
    if front < r.get("minFrontM", 0):
        return "front %.1f m is under %g m" % (front, r["minFrontM"])
    if mode in r.get("modes", ()):
        return "mode %s is refused" % mode


def chain(name, sp):
    """The styles to try for a pick, in order: the pick, its fallback list, the other styles of the mix by weight (then name)."""
    first = data.load("style", name).get("refuse", {}).get("fallback", [])
    rest = [e["style"] for e in sorted(sp["styles"], key=lambda e: (-e["weight"], e["style"])) if e["weight"] > 0]
    never = {e["style"] for e in sp["styles"] if e["weight"] <= 0}  # weight 0 means never, also through a fallback list
    return list(dict.fromkeys(n for n in [name, *first, *rest] if n not in never))


def reference(block, sp, seed):
    """The common value of a block for keep: one draw from the heights (or storey counts) that the mix gives, by weight."""
    (what, _), = sp["keep"].items()
    vals = {}
    for e in sp["styles"]:
        st = data.load("style", e["style"])
        sy = data.load("system", st["constructionSystem"])
        opts = street_options(st, e.get("override"))
        for n, w in opts.items():
            m = eave(st, sy, n) if what == "eave" else n
            vals[m] = vals.get(m, 0.0) + e["weight"] * w / sum(opts.values())
    return data.pick(dict(sorted(vals.items())), data.draw(block, sp["seed"] if sp["seed"] is not None else seed, "band"))


def banded(name, entry, sp, ref):
    """The storey options of one lot within the band of ref: the options of its style whose value is in the band, or the nearest one."""
    (what, band), = sp["keep"].items()
    st = data.load("style", name)
    sy = data.load("system", st["constructionSystem"])
    opts = street_options(st, entry.get("override") if entry else None)
    m = lambda n: eave(st, sy, n) if what == "eave" else n
    ok = {n: w for n, w in opts.items() if abs(m(n) - ref) <= band + 1e-9}
    met = bool(ok)
    ok = ok or {min(opts, key=lambda n: (abs(m(n) - ref), n)): 1.0}
    return {str(n): w for n, w in sorted(ok.items())}, met


def assign(lots, mixes, mode=None, seed=0):
    """{lot id: {style, level, key, override, refused, all_refused}} for every lot. mixes: normalise() output. A choice depends only on the lot, its
    mix and the seed, except choice stratified, where it also depends on the other lots of the block that read the same mix."""
    src = {l["id"]: source(l, mixes) for l in lots}
    mseed = lambda i: src[i][2]["seed"] if src[i][2]["seed"] is not None else seed
    groups, rank = {}, {}
    for l in lots:
        lv, key, sp = src[l["id"]]
        if sp["choice"] == "stratified":
            groups.setdefault((lv, key, l.get("block")), []).append(l["id"])
    for gk, ids in groups.items():
        shift = data.draw("|".join(map(str, gk)), mseed(ids[0]), "rank")  # per block: the error of small blocks averages out
        for r, i in enumerate(sorted(ids, key=lambda i: (data.draw(i, mseed(i), "style"), i))):
            rank[i] = (r + shift) / len(ids)
    out = {}
    for l in lots:
        lv, key, sp = src[l["id"]]
        name = data.pick({e["style"]: e["weight"] for e in sp["styles"]}, rank.get(l["id"], data.draw(l["id"], mseed(l["id"]), "style")))
        order, refused, got = chain(name, sp), [], None
        for n in order:
            why = None if l.get("invalid") else refusal(data.load("style", n), l, mode)  # a lot that cannot be read has no area to refuse
            if why:
                refused.append({"style": n, "why": why})
            elif got is None:
                got = n
                break
        got = got or name  # every style refuses: the pick is built and the report says so
        entry = next((e for e in sp["styles"] if e["style"] == got), None)
        ov = dict(entry["override"]) if entry and entry.get("override") else {}
        notes = []
        if sp["keep"] and l.get("block") is None:
            notes.append({"kind": "keep_no_block", "why": "keep needs a block id and the lot has none, so keep is not applied"})
        elif sp["keep"]:
            ov["storeys"], met = banded(got, entry, sp, reference(l["block"], sp, mseed(l["id"])))
            if not met:
                (what, band), = sp["keep"].items()
                notes.append({"kind": "keep_not_met", "block": l["block"], "value": band, "why": "no storey option of %s is within keep %s %g of the block reference, the nearest is used" % (got, what, band)})
        out[l["id"]] = {"style": got, "level": lv, "key": key, "override": ov, "refused": refused, "all_refused": len(refused) == len(order), "notes": notes}
    return out


def report(buildings, mixes, lots=None):
    """Asked and got shares per (level, key): [{level, key, lots, asked: {style: share}, got: {style: share}, refused: n}], sorted by level then key.
    asked is the weights of the mix, got is the share of the buildings that read it (counted by their style). A building with no mix_from is left out.
    With lots (the lots of the file), a mix for a zone, block or lot id that no lot has gets a row with lots 0 and unused true: the id is probably a typo."""
    rows = {}
    for b in buildings:
        if "mix_from" in b:
            r = rows.setdefault((b["mix_from"], b.get("mix_key")), {"level": b["mix_from"], "key": b.get("mix_key"), "lots": 0, "got": {}, "refused": 0})
            r["lots"] += 1
            r["got"][b["style"]] = r["got"].get(b["style"], 0) + 1
            r["refused"] += any(x["kind"] == "style_refused" for x in b["report"])
    out = []
    for (lv, key), r in sorted(rows.items(), key=lambda kv: (LEVELS.index(kv[0][0]), kv[0][1] or "")):
        out.append({**r, "asked": asked_of(spec_of(lv, key, mixes)), "got": {k: round(v / r["lots"], 6) for k, v in sorted(r["got"].items())}})
    for lv, field in (("zone", "zone"), ("block", "block"), ("lot", "id")):
        have = {l.get(field) for l in lots or ()}
        for key in sorted(k for k in mixes[lv] if lots is not None and k not in have):
            out.append({"level": lv, "key": key, "lots": 0, "got": {}, "refused": 0, "unused": True, "asked": asked_of(mixes[lv][key])})
    return out


def asked_of(sp):
    t = sum(e["weight"] for e in sp["styles"])
    return {n: round(sum(e["weight"] for e in sp["styles"] if e["style"] == n) / t, 6) for n in sorted(e["style"] for e in sp["styles"])}
