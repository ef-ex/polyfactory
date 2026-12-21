"""What an edit list (edits.py) asks of one build: the Plan that build.city reads, and the values that the build takes from it.

A Plan holds per lot id the pins (style, override, storeys, mode, seed), the deleted lots, the frozen buildings (snapshots) and the element sets
(a field and a value for every id that matches a pattern). The build asks it for the values of one building and tells it what it used, so an edit
that nothing used is reported (edit_missed). Patterns are fnmatch patterns over element ids, for example b:l1/v1/s2/w*/o*/hood; case counts, and the
part before the first slash is the building id.
"""
from fnmatch import fnmatchcase

from . import facade

ROLES = ("frame", "sash", "leaf", "fanlight", "surround", "sill", "hood", "bracket", "keystone", "apron")  # the module roles of an opening (not band or console)
FIELDS = ROLES + ("wall", "plinth", "storey_height", "room_type")
BUILDING_FIELDS = ("wall", "plinth")  # fields of a whole building: the pattern is a building id
PIECE_SUFFIX = ("", ".l", ".r", ".t")  # two of a kind get .l, .r or .t (facade.py)


class Plan:
    def __init__(self):
        self.pins, self.deleted, self.frozen = {}, {}, {}  # lot id: pin dict; lot id: edit id; lot id: (edit id, building snapshot)
        self.construct = []  # (edit id, building id pattern or None, shape or None) of the construct edits
        self.interior = []  # (edit id, building id pattern or None, shape or None, era or None) of the interior edits
        self.layout = []  # (edit id, op, pattern, argument) of the edits of the interior layout: delete_wall, move_wall, merge_flats
        self.superseded = set()  # edit ids of replaces that a later replace of the same target took over
        self.sets, self.replaces, self.notes = [], [], []  # sets: (edit id, pattern, field, value); replaces: (edit id, pattern, file); notes: entries for edit_report
        self.sig_in, self.sig_out = {}, {}  # edit id: {target id: signature} the edit was made with (in its entry); the signatures that this build saw (the entry takes them if it has none)
        self.hits, self.edited, self.rejected, self.want = {}, {}, {}, {}  # edit id: ids it changed; building id: edit ids; (edit id, building id): why; (opening id, role): (edit id, module)

    def hit(self, eid, bid, i):
        self.hits.setdefault(eid, set()).add(i)
        self.edited.setdefault(bid, set()).add(eid)

    def reject(self, eid, bid, why):
        self.rejected.setdefault((eid, why), set()).add(bid)

    def mine(self, bid, fields):
        return [s for s in self.sets if s[2] in fields and fnmatchcase(bid, s[1].split("/")[0])]

    def heights(self, bid, style, rec):
        """f(k, n): the height set for storey n of volume k of the building (or None), and it records {storey id: height} in rec."""
        mine = self.mine(bid, ("storey_height",))
        rng = style.get("storeyHeightRangeM")

        def f(k, n):
            sid, got = "%s/v%d/s%d" % (bid, k, n), None
            for eid, pat, _, v in mine:
                if not fnmatchcase(sid, pat):
                    continue
                if rng and rng[0] <= v <= rng[1]:
                    got = rec[sid] = v
                    self.hit(eid, bid, sid)
                else:
                    self.reject(eid, bid, "storey height %g m is outside %s of style %s" % (v, "the range %g to %g m" % tuple(rng) if rng else "any range: the style has no storeyHeightRangeM", style["styleId"]))
            return got
        return f

    def modules(self, els, bid, style):
        """{opening id: {role: module or None}} for the module sets of the building. None drops the part. A value that is no module of the role in the style's kit is rejected."""
        mine, out = self.mine(bid, ROLES), {}
        if not mine:
            return out
        kit = style["facade"]["kit"]
        K = facade.kit(kit)["modules"]
        for o in (e for e in els if e["kind"] == "opening"):
            for eid, pat, role, v in mine:
                got = next((i for i in [o["id"]] + [o["id"] + "/" + role + x for x in PIECE_SUFFIX] if fnmatchcase(i, pat)), None)
                if got is None:
                    continue
                if v != "none" and K.get(v, {}).get("pc_role") != role:
                    self.reject(eid, bid, "%r is no module of role %s in the kit %s; allowed: %s, or none" % (v, role, kit, ", ".join(sorted(n for n, m in K.items() if m["pc_role"] == role))))
                    continue
                out.setdefault(o["id"], {})[role] = None if v == "none" else v
                self.want[(o["id"], role)] = (eid, v)
                self.hit(eid, bid, got)
        return out

    def colours(self, bid, style):
        """{"wall": palette name, "plinth": palette name} for the sets of the building (only the names that are in its palette)."""
        out, pal = {}, style["facade"]["palette"]
        for eid, pat, f, v in self.mine(bid, BUILDING_FIELDS):
            names = [e["name"] for e in pal[f + "s"]]
            if fnmatchcase(bid, pat) and v in names:
                out[f] = v
                self.hit(eid, bid, bid)
            elif fnmatchcase(bid, pat):
                self.reject(eid, bid, "%r is no %s colour of style %s; allowed: %s" % (v, f, style["styleId"], ", ".join(names)))
        return out
