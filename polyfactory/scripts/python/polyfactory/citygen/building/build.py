"""The building description: one dict per building, made from a lot, a style, a shape mode and a seed.

Elements are a flat list. Kinds and their IFC words (ISO 16739):
  building  IfcBuilding        one per building, its geometry is the footprint
  storey    IfcBuildingStorey  one per storey, parent is its volume
  volume    no IFC word        a part of the building with one height, for example a wing (IfcBuildingElementPart is the closest)
Every element has id, kind, parent, level and its geometry (polygon, z0, height). These are level "mass". The structure level adds walls,
slabs, bays and roofs (structure.py); with it the building has `levels`. The shell level adds openings (shell.py), the facade level bands, cornices and kit pieces
(facade.py) and the building key `colours`. The construction and interior levels add elements later. Ids come from the place: <building>/v<k>/s<n>.
"""
import copy
import json

from . import construction as constructionmod, data, facade, footprint, interior as interiormod, lot as lotmod, mass, mix as mixmod, shell, structure
from .geom import area, contains, edges, point_seg, tidy

VERSION = 1
LEVELS = ("mass", "structure", "shell", "facade")  # the default levels; ("mass",) gives the BV1 output byte for byte, ("mass", "structure") the BV2 output,
# ("mass", "structure", "shell") the BV3a output; each level needs the one before


def clean(x):
    """Round floats to 1e-9 (far below every check tolerance of 1e-6), turn tuples into lists, no negative zero."""
    if isinstance(x, float):
        return round(x, 9) + 0.0
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    return [clean(v) for v in x] if isinstance(x, (list, tuple)) else x


def empty(lot, mix, mode, seed, entry, pick=None):
    """A building with no footprint and no elements: the report entry says why."""
    name = pick["style"] if pick else lot.get("style") or data.pick(mix, data.draw(lot["id"], seed, "style"))
    b = {"id": "b:" + lot["id"], "lot": lot["id"], "style": name, "seed": seed, "mode": mode, "level": "mass",
         "envelope": {"polygon": None, "setbacks": []}, "footprint": None, "report": [entry], "elements": []}
    return clean(with_pick(b, pick))


def with_pick(b, pick):
    """The mix facts of a building (BV4): the level and key its mix came from, the override of its mix entry, the styles that refused its lot.
    Without a pick the building has none of these keys, which keeps the BV1 to BV3b output byte for byte."""
    if pick:
        if pick["level"] is not None:  # a pinned building (edits) in a file without mixes has none
            b["mix_from"] = pick["level"]
        if pick["key"] is not None:
            b["mix_key"] = pick["key"]
        if pick["override"]:
            b["override"] = pick["override"]
        b["report"] = [{"kind": "style_refused", **r} for r in pick["refused"]] + pick.get("notes", []) + (
            [{"kind": "style_refused_all", "why": "every style of the mix refuses the lot, the first pick is built"}] if pick["all_refused"] else []) + b["report"]
    return b


def build(lot, mix, mode=None, seed=0, levels=LEVELS, raw=False, pick=None, plan=None):
    """One building description for a lot (see lot.normalise). mix: {style: weight}. mode: "lot", "fit" or None (the style decides).
    levels: which levels to make, "mass" is always made. pick: the result of mix.assign for this lot (then `mix` is not read).
    plan: the edits (plan.Plan), here only the storey heights."""
    if lot.get("invalid"):
        return empty(lot, mix, mode, seed, {"kind": "lot_invalid", "why": lot["invalid"]}, pick)
    if lot.get("fp_invalid"):
        return empty(lot, mix, "given", seed, {"kind": "fp_invalid", "why": lot["fp_invalid"], "points": lot["footprint"]}, pick)
    key = (lot["id"], seed)
    name = pick["style"] if pick else lot.get("style") or data.pick(mix, data.draw(*key, "style"))
    style = data.styled(name, pick and pick["override"])
    system = data.load("system", style["constructionSystem"])
    fpr, report = style["footprint"], []
    mode = "given" if lot.get("footprint") else mode or data.pick(fpr["modes"], data.draw(*key, "mode"))
    if mode in ("lot", "fit") and mode not in fpr["modes"]:  # a mode with weight 0 is never drawn but still allowed on request
        report.append({"kind": "mode_not_allowed", "mode": mode})
    ds, loops = footprint.envelope(lot, style)
    env = tidy(loops[0]) if loops else None
    if not loops:
        report.append({"kind": "inset_empty", "why": "the setbacks leave no room in the lot"})
        if mode != "given" and (fpr.get("minAreaM2") or fpr.get("minWidthM")):  # no room is also under the minimum, as Vienna says for a sliver
            report.append({"kind": "footprint_too_small", "area": 0.0, "width": 0.0, "minAreaM2": fpr.get("minAreaM2", 0.0), "minWidthM": fpr.get("minWidthM", 0.0)})
    elif len(loops) > 1:
        report.append({"kind": "inset_split", "pieces": len(loops), "why": "the setbacks cut the lot in pieces, the largest is used"})
    fp = None
    if mode == "given":
        fp = footprint.given(lot)
        if not contains(lot["polygon"], fp["outer"]):
            report.append({"kind": "fp_outside_lot"})
    elif env and mode == "lot":
        fp = {"outer": env, "holes": [], "shape": None}
    elif env and mode == "fit":
        fp, tried = footprint.fit(lot, style, env, key)
        if not fp:
            report.append({"kind": "fp_nofit", "tried": tried})
        elif tried[0]["shape"] != fp["shape"]["id"]:
            report.append({"kind": "shape_fallback", "wanted": tried[0]["shape"], "used": fp["shape"]["id"]})
    small = fp and footprint.too_small(fp, fpr)
    if small:
        report.append({"kind": "footprint_too_small", **small})
        fp = None
    b = {"id": "b:" + lot["id"], "lot": lot["id"], "style": name, "seed": seed, "mode": mode, "level": "mass",
         "envelope": {"polygon": env, "setbacks": ds}, "footprint": None, "report": report, "elements": []}
    with_pick(b, pick)
    report = b["report"]
    if fp:
        heights = {}
        vols, rep = mass.volumes(style, system, fp, lot, key, plan and plan.heights(b["id"], style, heights))
        report += rep
        b["footprint"] = {"outer": fp["outer"], "holes": fp["holes"], "shape": fp["shape"]}
        b["elements"] = elements(b["id"], vols, fp)
        if heights:
            b["set"] = {"heights": heights}
        cover = (area(fp["outer"]) - sum(area(h) for h in fp["holes"])) / area(lot["polygon"])
        if cover > fpr["maxCover"] + 1e-9 and mode != "lot":  # in mode lot the footprint is the lot by design, so its cover is no finding
            report.append({"kind": "cover_over_max", "cover": cover, "max": fpr["maxCover"]})
        over = [v["id"] for v in b["elements"] if v["kind"] == "volume" and v["storeys"] > system["maxStoreys"]]
        if over:
            report.append({"kind": "storeys_over_max", "volumes": over, "max": system["maxStoreys"]})
    if "structure" in levels or "shell" in levels or "facade" in levels:
        add_structure(b, lot)
    if "shell" in levels or "facade" in levels:
        add_shell(b, lot)
    if "facade" in levels:
        add_facade(b, seed)
    return b if raw else clean(b)


def party_edges(lot, rings):
    """[(p, q, owners)] for the edges of the lot that touch a neighbour: the edge pq has role side, or another lot of the input shares it.
    `rings` is {edge index: [(id of the neighbour building, its footprint edges, its party walls as (line, z0, z1))]} for the neighbours with a smaller
    lot id that have a building. The party wall of an edge is built by the building with the smaller lot id, up to its own height, so those neighbours
    are the possible owners."""
    return [(p, q, rings.get(i, [])) for i, ((p, q), role) in enumerate(zip(edges(lot["polygon"]), lot["roles"])) if role == "side" or i in rings]


def front_edges(lot):
    """The edges of the lot with role front, as segments."""
    return [e for e, r in zip(edges(lot["polygon"]), lot["roles"]) if r == "front"]


def add_structure(b, lot, rings=None):
    """The structure level of a building made with the mass level. rings: see party_edges, None for a lot with no neighbours in the input."""
    if not b["footprint"]:
        return
    style = data.styled(b["style"], b.get("override"))
    els, rep = structure.make(b["id"], b["elements"], style, data.load("system", style["constructionSystem"]), party_edges(lot, rings or {}), front_edges(lot))
    b["elements"] += els
    b["levels"] = ["mass", "structure"]
    b["report"] += rep


def add_shell(b, lot):
    """The shell level of a building made with the structure level: the openings of its facade walls."""
    if not b["footprint"]:
        return
    els, rep = shell.make(b["elements"], data.styled(b["style"], b.get("override")), front_edges(lot), edges(lot["polygon"]))
    b["elements"] += els
    b["levels"].append("shell")
    b["report"] += rep


def add_facade(b, seed, others=(), plan=None):
    """The facade level of a building made with the shell level (a style without a facade block gets none). others: facade.others_of, the volumes of
    the buildings next to it. plan: the module and colour edits (b["set"] keeps what they did)."""
    if not b["footprint"]:
        return
    style = data.styled(b["style"], b.get("override"))
    if "facade" not in style:
        return
    mods, cols = plan.modules(b["elements"], b["id"], style) if plan else {}, plan.colours(b["id"], style) if plan else {}
    els, rep = facade.make(b["elements"], style, b["lot"], seed, others, mods)
    b["elements"] += els
    b["levels"].append("facade")
    b["colours"] = facade.colours(style, b["lot"], seed, cols)
    b["report"] += rep
    for k, v in (("modules", mods), ("colours", cols)):
        if v:
            b.setdefault("set", {})[k] = v
    for oid, roles in mods.items():  # an edit whose module did not come out (no room, or the rule drops it) is said, never silent
        for role, m in roles.items():
            if m and not any(e["kind"] == "facade" and e["parent"] == oid and e["part"] == role and e["module"] == m for e in els):
                b["report"].append({"kind": "edit_no_effect", "edit": plan.want[(oid, role)][0], "opening": oid, "role": role, "module": m, "why": "the module has no room here (see facade_dropped) or it is left out"})


def elements(bid, vols, fp):
    top = max(v["z0"] + sum(v["heights"]) for v in vols)
    out = [{"id": bid, "kind": "building", "parent": None, "level": "mass", "polygon": fp["outer"], "holes": fp["holes"], "z0": 0.0, "height": top}]
    for k, v in enumerate(vols, 1):
        vid = "%s/v%d" % (bid, k)
        out.append({"id": vid, "kind": "volume", "parent": bid, "level": "mass", "role": v["role"], "polygon": v["polygon"],
                    "z0": v["z0"], "height": sum(v["heights"]), "storeys": v["storeys"]})
        z = v["z0"]
        for n, h in enumerate(v["heights"], 1):
            out.append({"id": "%s/s%d" % (vid, n), "kind": "storey", "parent": vid, "level": "mass", "number": n, "polygon": v["polygon"], "z0": z, "height": h})
            z += h
    return out


def safe(lot, mix, mode, seed, levels=LEVELS, raw=False, pick=None, plan=None):
    """build, but an error in one lot becomes the report entry lot_error of that lot, so it cannot stop a city."""
    try:
        return build(lot, mix, mode, seed, levels, raw, pick, plan)
    except Exception as e:
        return empty(lot, mix, mode, seed, {"kind": "lot_error", "why": "%s: %s" % (type(e).__name__, e)}, pick)


def pin_pick(pk, pin, l, mix, seed, plan):
    """The pick of a pinned lot (pk is its pick from the mixes, or None without mixes): the pinned style, override and storeys over it. A pinned storey
    count that the style does not allow is left out and noted (edit_missed)."""
    if not pin or not {"style", "override", "storeys", "pick"} & set(pin):
        return pk
    base = {**(pk or {"level": None, "key": None, "refused": [], "all_refused": False, "notes": [], "override": {},
                      "style": l.get("style") or data.pick(mix, data.draw(l["id"], seed, "style"))}), **pin.get("pick", {})}
    if "style" in pin:
        base.update(style=pin["style"], override={}, **({} if "pick" in pin else {"refused": [], "all_refused": False, "notes": []}))
    if "override" in pin:
        base["override"] = pin["override"]
    if "storeys" in pin:
        st = data.load("style", base["style"])
        top = max([data.load("system", st["constructionSystem"])["maxStoreys"]] + [int(k) for k in st["volumeTopology"]["volumes"][0].get("storeysOptions", {})])
        if 1 <= pin["storeys"] <= top:
            base["override"] = {**base["override"], "storeys": {str(pin["storeys"]): 1}}
        else:
            plan.notes.append({"kind": "edit_missed", "edit": pin["storeys_edit"], "op": "set_storeys", "target": "b:" + l["id"],
                               "why": "style %s allows 1 to %d storeys, not %d" % (base["style"], top, pin["storeys"])})
    return base


def city(lots, mix, mode=None, seed=0, levels=LEVELS, mixes=None, plan=None, construct=(), interior=(), era=None):
    """The file: lots as given (sorted by id) and one building per lot. The masses are made first, then the structure of each building, which
    needs to know the neighbours (party walls). mixes: the `mixes` of the input (mix.py), or None for the BV1 to BV3b way (`mix` weights, no new keys);
    with mixes the file has the keys `mixes` and `mix_report`, its lots have block and zone, and its buildings have mix_from.
    plan: the edits of an edit list (plan.Plan, made by edits.py), or None. A pinned lot keeps its style, mode, seed and storeys; a deleted lot has
    no building; a frozen lot has its stored building; sets change storey heights, kit modules and colours. A lot that no edit names builds as without a plan."""
    if mixes is not None:
        mixes = mixmod.normalise(mixes, lots)
        picks = mixmod.assign(lots, mixes, mode, seed)
    pins = plan.pins if plan else {}
    seeds, modes = ({l["id"]: pins.get(l["id"], {}).get(k, d) for l in lots} for k, d in (("seed", seed), ("mode", mode)))
    pk = {l["id"]: pin_pick(mixes is not None and picks[l["id"]], pins.get(l["id"]), l, mix, seed, plan) for l in lots}

    def first(l):
        i = l["id"]
        if plan and i in plan.deleted:
            return empty(l, mix, modes[i], seeds[i], {"kind": "building_deleted", "edit": plan.deleted[i]}, pk[i])
        if plan and i in plan.frozen:
            return copy.deepcopy(plan.frozen[i][1])
        return safe(l, mix, modes[i], seeds[i], ("mass",), raw=True, pick=pk[i], plan=plan)
    bs = [first(l) for l in lots]  # not rounded yet: the structure is made from the exact masses
    if "structure" in levels or "shell" in levels or "facade" in levels:
        near = lotmod.neighbours(lots)
        by = {b["lot"]: b for b in bs}
        for l, b in zip(lots, bs):
            if plan and l["id"] in plan.frozen:
                continue
            walls = lambda o: [(w["line"], w["z0"], w["z0"] + w["height"]) for w in by[o]["elements"] if w["kind"] == "wall" and w.get("party")]  # the smaller id is made first
            rings = {i: [("b:" + o, edges([tuple(p) for p in by[o]["footprint"]["outer"]]), walls(o)) for o in sorted(ids) if o < l["id"] and by[o]["footprint"]] for i, ids in near[l["id"]].items()}
            try:
                add_structure(b, l, rings)
                if "shell" in levels or "facade" in levels:
                    add_shell(b, l)
                if "facade" in levels:
                    add_facade(b, b["seed"], facade.others_of(bs, b), plan)
            except Exception as e:  # one lot cannot stop a city
                b.clear()
                b.update(empty(l, mix, modes[l["id"]], seeds[l["id"]], {"kind": "lot_error", "why": "%s: %s" % (type(e).__name__, e)}, pk[l["id"]]))
    pi = plan.interior if plan else []
    if interior or pi:  # the interior level, only for the buildings named (build --interior, edit op interior); it comes before the construction level, which builds its walls
        for l, b in zip(lots, bs):
            if plan and l["id"] in plan.frozen:
                continue
            hits = [(eid, e) for eid, pat, shape, e in pi if constructionmod.selected(b, [pat] if pat else [], [shape] if shape else [], l)]
            for eid, _ in hits:
                plan.hit(eid, b["id"], b["id"])
            if hits or constructionmod.selected(b, interior):
                interiormod.add(b, front_edges(l), era, next(((eid, e) for eid, e in reversed(hits) if e), None), plan)
    pc = plan.construct if plan else []
    if construct or pc:  # the construction level, only for the buildings named (build --construct, edit op construct)
        for l, b in zip(lots, bs):
            if plan and l["id"] in plan.frozen:
                continue
            hits = [eid for eid, pat, shape in pc if constructionmod.selected(b, [pat] if pat else [], [shape] if shape else [], l)]
            for eid in hits:
                plan.hit(eid, b["id"], b["id"])
            if hits or constructionmod.selected(b, construct):
                constructionmod.add(b)
    for l, b in zip(lots, bs):  # which edits made this building what it is (a frozen building has its own)
        pin = pins.get(l["id"], {})
        ids = sorted(set(plan.edited.get(b["id"], ())) | set(pin.get("edits", ())) | ({plan.deleted[l["id"]]} if plan and l["id"] in plan.deleted else set())) if plan and l["id"] not in plan.frozen else []
        if ids:
            b["edited"] = ids
        if pin and {"style", "mode", "seed", "storeys"} & set(pin) and l["id"] not in plan.frozen:
            b["pinned"] = sorted({"style", "mode", "seed", "storeys"} & set(pin))
    out = {"version": VERSION, "seed": seed, "lots": [clean({k: l[k] for k in ("id", "polygon", "roles") + (("block", "zone") if mixes is not None else ()) if k in l}) for l in lots], "buildings": [clean(b) for b in bs]}
    if mixes is not None:
        out["mixes"] = mixes
        out["mix_report"] = clean(mixmod.report(out["buildings"], mixes, out["lots"]))
    return out


def save(c, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(c, indent=1) + "\n")
