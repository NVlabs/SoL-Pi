# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
extends SceneTree
# ldtkkit probe (Godot 4.7, headless). godot --headless --path GAME --script res://__ldtkkit_probe.gd -- OUT_DIR SETTLE RAYS_JSON
# Instances the main scene with the tree paused for one frame (scene _ready runs, nothing moves), records level nodes,
# TileMapLayers (cells, which tiles are solid), LDtk-ish nodes (meta ldtk_iid, importer placeholders, collision
# objects under a level), draw ranks [canvas layer, absolute z, tree order]; then unpauses, runs SETTLE physics frames,
# records character bodies and casts the rays (characters excluded). Writes OUT_DIR/probe.json. 240 s watchdog.

var out_dir := ""
var P := {"stage": "start", "errors": []}
var order := 0


func _save() -> void:
	var f := FileAccess.open(out_dir.path_join("probe.json"), FileAccess.WRITE)
	f.store_string(JSON.stringify(P, " "))
	f.close()


func _v(p: Vector2) -> Array:
	return [snappedf(p.x, 0.01), snappedf(p.y, 0.01)]


func _walk(n: Node, layer: int, z: int, ranks: Dictionary) -> void:
	var lz := z
	var ll := layer
	if n is CanvasLayer:
		ll = (n as CanvasLayer).layer
		lz = 0
	if n is CanvasItem:
		var ci := n as CanvasItem
		lz = (z + ci.z_index) if ci.z_as_relative else ci.z_index
		ranks[n] = [ll, lz, order, ci.is_visible_in_tree()]
	order += 1
	for c in n.get_children():
		_walk(c, ll, lz, ranks)


func _span(n: Node, ranks: Dictionary) -> Array:
	var lo = null
	var hi = null
	var stack := [n]
	while not stack.is_empty():
		var m: Node = stack.pop_back()
		if ranks.has(m) and ranks[m][3]:
			var r: Array = ranks[m].slice(0, 3)
			if lo == null or _lt(r, lo):
				lo = r
			if hi == null or _lt(hi, r):
				hi = r
		for c in m.get_children():
			stack.append(c)
	return [lo, hi]


func _lt(a: Array, b: Array) -> bool:
	for i in 3:
		if a[i] != b[i]:
			return a[i] < b[i]
	return false


func _level_of(n: Node) -> String:
	var p := n
	while p != null:
		if String(p.name).begins_with("Level_"):
			return String(p.name)
		p = p.get_parent()
	return ""


func _shapes(n: Node) -> Array:
	var out := []
	if n is CollisionObject2D:
		var co := n as CollisionObject2D
		for oid in co.get_shape_owners():
			var ow = co.shape_owner_get_owner(oid)
			var t: Transform2D = ow.transform if ow is Node2D else Transform2D()
			for k in co.shape_owner_get_shape_count(oid):
				var s: Shape2D = co.shape_owner_get_shape(oid, k)
				var d := {"class": s.get_class(), "offset": _v(t.origin), "disabled": co.is_shape_owner_disabled(oid)}
				var r := s.get_rect()
				d["size"] = _v(r.size * t.get_scale().abs())
				out.append(d)
	return out


func _solid_tiles(ts: TileSet) -> Array:
	var out := []
	if ts == null or ts.get_physics_layers_count() == 0:
		return out
	for i in ts.get_source_count():
		var sid := ts.get_source_id(i)
		var s := ts.get_source(sid) as TileSetAtlasSource
		if s == null:
			continue
		for t in s.get_tiles_count():
			var c := s.get_tile_id(t)
			var td := s.get_tile_data(c, 0)
			for pl in ts.get_physics_layers_count():
				if td != null and td.get_collision_polygons_count(pl) > 0:
					out.append([sid, c.x, c.y, s.resource_name])
					break
	return out


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	out_dir = args[0]
	var settle := int(args[1])
	var rays: Array = JSON.parse_string(args[2]) if args.size() > 2 else []
	create_timer(240.0).timeout.connect(func():
		P["errors"].append("watchdog: probe did not finish in 240 s (stage %s)" % P["stage"])
		_save()
		quit(3))
	P["godot"] = Engine.get_version_info()["string"]
	var ms: String = ProjectSettings.get_setting("application/run/main_scene", "")
	P["main_scene"] = ms
	P["viewport"] = [ProjectSettings.get_setting("display/window/size/viewport_width"), ProjectSettings.get_setting("display/window/size/viewport_height")]
	if ms == "" or not ResourceLoader.exists(ms):
		P["errors"].append("main scene missing: '%s'" % ms)
		_save()
		quit(0)
		return
	var ps = load(ms)
	if not (ps is PackedScene):
		P["errors"].append("main scene is not a PackedScene")
		_save()
		quit(0)
		return
	var scene: Node = ps.instantiate()
	paused = true
	root.add_child(scene)
	await process_frame
	var ranks := {}
	_walk(root, 0, 0, ranks)
	var all_nodes := []
	var stack := [scene]
	while not stack.is_empty():
		var n: Node = stack.pop_front()
		all_nodes.append(n)
		for c in n.get_children():
			stack.append(c)
	var levels := []
	var tms := []
	var ents := []
	for n in all_nodes:
		var lvl := _level_of(n)
		if String(n.name).begins_with("Level_") and n is Node2D:
			levels.append({"name": String(n.name), "path": str(scene.get_path_to(n)), "pos": _v((n as Node2D).global_position),
						   "class": n.get_class()})
		if n is TileMapLayer:
			var tm := n as TileMapLayer
			tms.append({"path": str(scene.get_path_to(tm)), "name": String(tm.name), "level": lvl, "pos": _v(tm.global_position),
						"cells": tm.get_used_cells().size(), "visible": tm.is_visible_in_tree(), "enabled": tm.enabled,
						"collision_enabled": tm.collision_enabled, "solid_tiles": _solid_tiles(tm.tile_set),
						"used": tm.get_used_cells().map(func(c): return [c.x, c.y, tm.get_cell_source_id(c), tm.get_cell_atlas_coords(c).x, tm.get_cell_atlas_coords(c).y]),
						"draw": _span(tm, ranks)})
		var scr = n.get_script()
		var placeholder: bool = scr != null and scr.get_global_name() == "LDTKEntity"
		if n.has_meta("ldtk_iid") or placeholder or (n is CollisionObject2D and lvl != ""):
			var e := {"path": str(scene.get_path_to(n)), "class": n.get_class(), "level": lvl,
					  "iid": str(n.get_meta("ldtk_iid")) if n.has_meta("ldtk_iid") else (str(n.get("iid")) if placeholder else ""),
					  "has_meta_iid": n.has_meta("ldtk_iid"), "placeholder": placeholder, "shapes": _shapes(n),
					  "groups": [], "draw": _span(n, ranks)}
			for g in n.get_groups():
				if not String(g).begins_with("_"):
					e["groups"].append(String(g))
			if n is Node2D:
				e["pos"] = _v((n as Node2D).global_position)
			ents.append(e)
	P["levels"] = levels
	P["tilemaps"] = tms
	P["entities"] = ents
	P["canvas_transform"] = [root.canvas_transform.x.x, root.canvas_transform.x.y, root.canvas_transform.y.x,
							 root.canvas_transform.y.y, root.canvas_transform.origin.x, root.canvas_transform.origin.y]
	_save()
	P["stage"] = "settle"
	var starts := {}
	for n in all_nodes:
		if n is CharacterBody2D:
			starts[n] = _v((n as Node2D).global_position)
	paused = false
	for i in settle:
		await physics_frame
	var bodies := []
	var exclude := []
	for n in all_nodes:
		if is_instance_valid(n) and n is CharacterBody2D:
			var b := n as CharacterBody2D
			exclude.append(b.get_rid())
	var space := scene.get_viewport().world_2d.direct_space_state
	for n in starts:
		if not is_instance_valid(n):
			continue
		var b := n as CharacterBody2D
		var q := PhysicsRayQueryParameters2D.create(b.global_position, b.global_position + Vector2(0, 4000))
		q.exclude = exclude
		var hit := space.intersect_ray(q)
		bodies.append({"path": str(scene.get_path_to(b)), "iid": str(b.get_meta("ldtk_iid", "")), "start": starts[n],
					   "end": _v(b.global_position), "velocity": _v(b.velocity),
					   "supported_2px": b.test_move(b.global_transform, Vector2(0, 2)),
					   "below": {"y": hit.position.y, "collider": str(scene.get_path_to(hit.collider)) if hit.collider is Node and scene.is_ancestor_of(hit.collider) else (hit.collider.get_class() if hit.collider else "")} if not hit.is_empty() else null})
	P["bodies"] = bodies
	P["stage"] = "rays"
	var res := []
	for r in rays:
		var q := PhysicsRayQueryParameters2D.create(Vector2(r[0], r[1]), Vector2(r[2], r[3]))
		q.exclude = exclude
		var hit := space.intersect_ray(q)
		res.append({"from": [r[0], r[1]], "to": [r[2], r[3]], "hit": not hit.is_empty(),
					"point": _v(hit.position) if not hit.is_empty() else null,
					"normal": _v(hit.normal) if not hit.is_empty() else null,
					"collider": (str(scene.get_path_to(hit.collider)) if hit.collider is Node and scene.is_ancestor_of(hit.collider) else "") if not hit.is_empty() else ""})
	P["rays"] = res
	P["stage"] = "done"
	_save()
	quit(0)
