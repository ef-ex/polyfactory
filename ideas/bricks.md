# Bricks: LEGO-style brick tools

Status: work in progress by Hannes, on branch `bricks` (worktree `F:\projects\polyfactory-bricks`).
The branch is not merged into `main`. No checks exist, and nobody has audited the tools.

This file owns the brick tools: the brick HDAs, the `pfbricks` Python module and the brick data.
An agent wrote it on 2026-12-14 from the git history, the HDA index sections and the Python source.
Nobody opened the tools in Houdini for it. Hannes must fill in the goal and the workflow (see "Open points").

## What exists on the branch

| File in `polyfactory/otls` | Node type | Label | Context |
|---|---|---|---|
| `pf_brick.hda` | `pf::brick::1.0` | PF Brick | SOP, 2 outputs |
| `pf_plate.hda` | `pf::plate::1.0` | PF Plate | SOP, 2 outputs |
| `pf_tile.hda` | `pf::tile::1.0` | PF Tile | SOP, 2 outputs |
| `pf_wedge_plate.hda` | `pf::wedge_plate::1.0` | PF Wedge Plate | SOP, 2 outputs |
| `pf_brick_builder.hda` | `PF::stud::1.0` | PF Stud | SOP |
| | `PF::Stud_Base::1.0` | PF Stud Base | SOP |
| | `pf::point_array::1.0` | PF Point Array | SOP |
| | `pf::place_pieces::1.0` | PF Place Pieces | SOP, 2 inputs |
| | `pf::birck_extrude::1.0` | PF Brick Extrude | SOP (the type name has the typo "birck") |
| | `pf::brick_tube::1.0` | PF Brick Tube | SOP |
| | `pf::prim_cross::1.0` | PF Prim Cross | SOP, 2 inputs |
| `pf_brick_mesh.hda` | `pf::brick_mesh::1.0.0` | PF Brick Mesh | SOP |
| | `pf::brick_mesh_maker::1.0.0` | PF Brick Mesh Maker | SOP |
| `pf_bricks.hda` | `pf::import_ldraw::1.0.0` | PF Import LDraw | SOP |
| | `pf::import_dat::1.0.0` | PF Import Dat | SOP |
| `pf_brick_setup.hda` | `pf::pf_brick_setup::1.0` | PF Brick Setup | LOP |
| `pf_plasticbrick.hda` | `pf::plasticbrick::1.0` | PF Plastic Brick | VOP (a material) |
| `pf_repeater.hda` | `pf::repeater::1.0` | PF Repeater | SOP, 1 input |

`pf_prim_cross.hda` (commit e597d46) also exists on `main`.

## Python module `pfbricks`

The module is in `polyfactory/scripts/python/pfbricks/`.

- `ldraw.py` reads LDraw `.dat` and `.ldr` files into Houdini geometry (`import_dat`, `import_ldr`, `setup_ldr`).
  It reads the LDraw colours (`get_colors`) and finds saved bricks in a Houdini brick library (`get_brick`).
- `rebrickable.py` reads the Rebrickable catalogue CSV files, for example the parts of one category.

## Data and setup

- `polyfactory/library/rebrickable/` holds the Rebrickable CSV export (27 MB): parts, part categories, colours, sets, themes, minifigs and the inventories.
- The LDraw parts library is not in the repository.
  The variable `PF_LDRAW` in `polyfactory.json` must point to it. The file holds the placeholder `path/to/ldraw/library`.
- A brick that is not in the library falls back to `polyfactory/geo/unknown_brick.bgeo.sc`.
- `rebrickable.py` finds its data through the variable `POLYFACTORY`.

## History

| Date | Commit | Change |
|---|---|---|
| 2021-12-28 | ae9f3f6 | First commit of the existing brick features |
| 2022-02-10 | 0f88074, eca1004 | `pfbricks` module, more brick builder tools |
| 2022-10-16 | d15c810 | Row and column start of the brick workflow |
| 2022-11-18 to 20 | a45a07d, 4954bdb | LDraw import code, brick HDAs merged in |
| 2023-07-02 | 86f8940 | Brick workflow refined |
| 2026-01-20 | ec52217 | Brick building workflow update: `pf_brick_setup` (LOP) and `pf_wedge_plate` added |
| 2026-02-16 | e597d46 | `pf_prim_cross` added |

## Open points

- Goal and end-to-end workflow: Hannes must describe what the tools are for and in which order an artist uses them.
- The tools are older than `ideas/conventions.md`. Nobody has checked them against it.
- A merge into `main` brings the 27 MB of Rebrickable CSV files along. Hannes must decide if they belong in git.
