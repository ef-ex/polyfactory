# citygen v1 street code (retired in N5)

This folder holds what citygen v2 replaced. Houdini does not load it: it has no otls, vex or scripts folder at the package root.
Nothing in the shipped package refers to it. A test (tests/streets/test_houdini.py) makes sure that no shipped file names a retired asset.

The folders keep the layout of the repository:

- otls: the seven v1 assets pf_citygen_field_grid, pf_citygen_field_radial, pf_citygen_junction, pf_citygen_mesh, pf_citygen_segmenter, pf_citygen_solver and pf_citygen_tracer.
- vex/include: pf_streetfield.vfl, pf_streetgraph.vfl, pf_streetjunction.vfl and pf_streetlots.vfl.
- python: plan.py (the junction planner) and profile.py (the old polyfactory/citygen/__init__.py, the cross-section profile code).
- tests: the v1 checks, their baseline and their cases. They do not run any more.

To use an asset from an old scene, install its file from the otls folder with hou.hda.installFile. The design history is in ideas/citygen_streets.md.
