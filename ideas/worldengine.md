# WORLDENGINE: the grand vision

Status: vision only. Hannes stated it on 2026-12-15, and this file records it in his words.
Nobody has designed the connections between the systems yet.

This file owns the vision across all polyfactory world systems and the data that passes between them.
Each system keeps its own owner doc (see the table below), and this file only links to them.
`citygen.md` stays the hub of the city systems, and its §4 contracts stay there.

## 1. The vision (Hannes, 2026-12-15)

> I wanna have an eco system in polyfactory where various different systems will work together.

> so this whole thing should be individual systems in the end which can work together

Each system is a standalone tool that an artist can use alone.
The systems also connect: one system's output is another system's input.
This is the same rule as the project instructions: a tool can consume another tool, but it does not become a part of it.

What he described, system by system:

- **Terrain.** Terrain can be built, and it will maybe produce maps that the biomes need, so that we know which plants grow where.
- **Rocks and cliffs.** "Also very important for the terrain."
- **Plants.** Tools generate the plants.
- **Biomes.** The biome tool scatters the plants, or actually grows them, so that the result looks natural.
- **City.** The city generator also reads the terrain, so it knows which things affect the street layout.
  It uses the plant generation for the foliage in the city.
- **Buildings.** A building generator that builds buildings close to reality: not only one exterior surface, but the bricks and the scaffolding of the building.
  This detail is "not active all the time but available if needed", for example for simulation.
- **Traffic and pedestrians.** The street network is the base for a traffic and pedestrian system.
- **Birds.** The system understands where birds would sit in the city.
- **Crowds.** Houdini's crowd system, or another crowd system, gives the city people who live there, or the impression of them.
- **Clouds.** A setup for clouds.

The earlier statement of the same goal is in [`citygen.md`](citygen.md) §1 (2026-08-08): "an entire environment with cities and forests", from terrain to vegetation to city.

## 2. The systems and where each one stands

| System | Owner doc | State on 2026-12-15 |
|---|---|---|
| Terrain | none yet. [`terrain_presets.md`](terrain_presets.md) is a tooling study only | No design |
| Rocks and cliffs | [`rocks.md`](rocks.md) (§4: terrain integration) | Study done. `pf_stylized_rock` shipped, the formation system is parked |
| Plants (trees, foliage) | [`foliage.md`](foliage.md) | Growth solver spec done, build parked |
| Biomes | [`foliage.md`](foliage.md) §8.1 and goal G3, [`citygen.md`](citygen.md) §3 | Plan: SideFX Labs Biomes places the seeds, no own design |
| City streets | [`citygen_streets.md`](citygen_streets.md) | v2 restart (agent-first) since 2026-12-15 |
| Buildings | [`citygen_buildings.md`](citygen_buildings.md) | Spec v0, stages up to B3 built |
| Traffic, pedestrians, crowds | [`citygen_simulation.md`](citygen_simulation.md) | Research and spec v0, no build |
| Birds | [`citygen_simulation.md`](citygen_simulation.md) §10.5b | Research and spec, no build |
| Clouds | none | Nothing exists |
| Modular assembly (used by city and buildings) | [`polychain.md`](polychain.md) | Built 2026-08-26 |

## 3. How the systems feed each other

```
rocks and cliffs ──► terrain ──► terrain maps ──► biomes ──► plant placement ──► plant generator
                       │                                                        ▲
                       ▼                                                        │
                 city streets ──► buildings ──► perch places ──► birds          │
                       │              │                                         │
                       │              └── city masks (parks, lots, streets) ────┘
                       ▼
               lane graph ──► traffic, pedestrians, crowds

clouds: no connection decided yet
```

Connections that a doc already decides:

- Terrain and city: [`citygen.md`](citygen.md) Contract 3. The street graph reads the base terrain. The streets then cut and fill the terrain, and the city geometry reads the final terrain.
- City and vegetation: [`citygen.md`](citygen.md) Contract 4. The city publishes masks (road, sidewalk, lot, building footprint, park) for the plant placement.
- Biome and city zoning use one mechanism: [`citygen.md`](citygen.md) §3.
- Biomes and the plant generator: [`foliage.md`](foliage.md) §8.1. Labs Biomes gives seed points and climate values, and the growth solver reads them.
- Rocks and terrain: [`rocks.md`](rocks.md) §4. The heightfield owns the large form, and the rock system adds detail on the steep zones.
- Streets and traffic: [`citygen_simulation.md`](citygen_simulation.md) §10 says what the street data must carry.

## 4. What is new in this statement

These points appear in no owner doc before 2026-12-15:

1. **Terrain is a system of its own.** No terrain design doc exists. It must name the maps that it publishes for the biomes.
2. **Biomes can grow plants, not only scatter them.** [`foliage.md`](foliage.md) plans scatter through Labs Biomes, with a variant library for forests (§10.1).
3. **Buildings in physical detail.** Bricks and scaffolding as an optional layer, for example for simulation. [`citygen_buildings.md`](citygen_buildings.md) names construction systems (mass masonry, timber frame) but builds the exterior only.
4. **Clouds.** No doc and no research exist.

## 5. Open questions

These questions are for Hannes. No system design starts from a guess about them.

1. Which maps must the terrain publish (for example height, slope, water flow, soil, temperature, moisture)?
2. Must the biome tool grow every plant, or grow a few and scatter copies of them?
3. What is the physical building detail for: destruction, construction animation, or something else?
4. Do the clouds belong to the terrain and weather of one place, or are they a free sky setup?
5. In which order are the systems built? `citygen.md` §6 orders only the city systems.
