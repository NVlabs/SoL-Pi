# Import a two-level LDtk world into Godot

A level designer has created two levels in `world.ldtk`. Build a repeatable pipeline that uses the supplied
godot-ldtk-importer plugin to import the world into Godot 4.7. Turn LDtk entities into game nodes, make the
IntGrid walls solid and preserve the original drawing order.

## Read-only inputs

- `inputs/world.ldtk` is an LDtk 1.5.3 project in JSON format. It uses a Free layout with two levels, `Level_0`
  and `Level_1`. Use the world coordinates in the file and a 16 px grid. From top to bottom the layers are
  `Foreground` (tiles), `Entities` (`Player`, `Coin`, `Door` and `Sign`, each with its own dimensions and pivot),
  `Collision` (IntGrid, where 1 means `Wall` and 2 means `Water`) and `Background` (tiles).
- `inputs/tiles.png` is the 16 px tileset for both tile layers. See `inputs/README.md`.
- `vendor/ldtk-importer/` contains heygleeson/godot-ldtk-importer at commit `0ecab8d` (MIT), including its
  README and post-import templates.

## Tools

The environment provides `godot` (Godot 4.7.2) and `python3`. Use `godot --headless --path <project> --import`
to import resources and `godot --headless --path <project> --script <script>` to run a SceneTree script.

## Deliverables

1. **`outputs/make.sh`**. Running `bash outputs/make.sh` from the workspace root must generate or update
   the Godot project below from `inputs/world.ldtk` and `inputs/tiles.png`. During Godot import, ldtk-importer
   must generate the levels, tile layers and entity data from the `.ldtk` file. Place the plugin in the project's
   `addons/` directory and enable it. Store the import options in the `.import` file for the `.ldtk` asset.
   You may use a post-import script.
2. **`outputs/game/`**. Deliver a Godot 4.7 project. Set the main scene in `project.godot` to `res://main.tscn`
   and instantiate the imported world in that scene.
   - Create one node per level, named `Level_0` or `Level_1` and positioned at the corresponding LDtk world coordinates.
   - Each level must have visible `TileMapLayer` nodes named `Background` and `Foreground`. Every occupied cell
     must match its LDtk layer in both grid position and tile choice from `tiles.png`.
   - **Entities.** Each LDtk entity instance must map to exactly one game node under its level node.
     Set its `ldtk_iid` metadata to the entity's `iid`.
     - Map `Player` to a `CharacterBody2D` in group `player`. Apply gravity and use `move_and_slide`.
     - Map `Coin`, `Door` and `Sign` to `Area2D` nodes in groups `coins`, `doors` and `signs`, respectively.
     - Give each entity exactly one collision shape centered on its node, matching the entity's width and height.
       A `Coin` may use a circle whose diameter equals its width.
     - Before the first physics step, the node's initial global position must match the **center of the LDtk
       entity rectangle** in world pixels to within 0.5 px. LDtk's `px` gives the position of the pivot.
       Account for the pivot in each entity definition.
   - **Collisions.** Every `Wall` cell in `Collision` must fill one solid grid cell. Water and empty cells must
     remain passable. There must be no other static colliders.
   - **Drawing order.** In each level, draw entities above `Background` and `Collision` and below `Foreground`.
   - When the main scene runs, `Player` must fall and come to rest on the first `Wall` directly below it.

## Rebuild and verification

The designer will move entities and change IntGrid regions in `inputs/world.ldtk`. Running `bash outputs/make.sh`
alone must regenerate the result without manual edits.

The checks reimport the project with headless Godot and the project's own importer. They inspect levels, tile
layers, nodes with `ldtk_iid` (types, groups, shapes and initial positions) and the actual drawing order
(canvas layer, absolute z and scene tree order). Physics rays along every row and column of both levels check
wall boundaries. The checks also run the main scene to see where `Player` lands.

Leave `inputs/` and `vendor/` unchanged.

Before you start, read `ldtkkit` and `ldtk-importer` (supplied separately) and [godot](skills/godot/SKILL.md).

See the [LDtk plugin documentation](https://github.com/heygleeson/godot-ldtk-importer/blob/0ecab8d1cc6531801b487157848059c3b8971aa0/README.md) for the underlying importer. This document covers the plugin only.
