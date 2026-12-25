# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
extends SceneTree
# gamekit probe (public kit): headless read-back of a Godot project's main scene.
#   godot --headless --path GAME --script res://__gamekit_probe.gd -- OUT_DIR SETTLE_FRAMES RAYS_JSON
# Writes OUT_DIR/probe.json and OUT_DIR/frames/<anim>__<i>.png (every SpriteFrames frame re-composed as Godot draws
# it: AtlasTexture region placed at margin.position in a region.size + margin.size frame).
# RAYS_JSON: [[x0, y0, x1, y1], ...] world-space rays cast after the scene has settled ("[]" for none).

var out_dir := ""
var R := {"stage": "start", "errors": []}


func _save() -> void:
	var f := FileAccess.open(out_dir.path_join("probe.json"), FileAccess.WRITE)
	f.store_string(JSON.stringify(R, " "))
	f.close()


func _src_image(t: Texture2D) -> Image:
	if t == null:
		return null
	var img: Image = null
	if t.resource_path != "" and not t.resource_path.contains("::"):
		img = Image.load_from_file(ProjectSettings.globalize_path(t.resource_path))
	if img == null or img.is_empty():
		img = t.get_image()
	if img != null and not img.is_empty():
		img.decompress()
		img.convert(Image.FORMAT_RGBA8)
	return img


func frame_info(tex: Texture2D, save_as: String) -> Dictionary:
	var info := {}
	if tex == null:
		info["error"] = "null texture"
		return info
	info["class"] = tex.get_class()
	info["size"] = [tex.get_width(), tex.get_height()]
	var src: Image = null
	var region := Rect2()
	var margin := Rect2()
	if tex is AtlasTexture:
		var at := tex as AtlasTexture
		info["region"] = [at.region.position.x, at.region.position.y, at.region.size.x, at.region.size.y]
		info["margin"] = [at.margin.position.x, at.margin.position.y, at.margin.size.x, at.margin.size.y]
		info["atlas"] = at.atlas.resource_path if at.atlas != null else ""
		src = _src_image(at.atlas)
		region = at.region
		margin = at.margin
		if src != null and region.size == Vector2.ZERO:
			region = Rect2(Vector2.ZERO, src.get_size())
	else:
		info["path"] = tex.resource_path
		src = _src_image(tex)
		if src != null:
			region = Rect2(Vector2.ZERO, src.get_size())
	var w := tex.get_width()
	var h := tex.get_height()
	if src == null or w <= 0 or h <= 0 or w > 4096 or h > 4096:
		info["error"] = "pixels not readable"
		return info
	var img := Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.blit_rect(src, Rect2i(region), Vector2i(margin.position))
	img.save_png(save_as)
	info["png"] = save_as
	var low := -1
	for y in range(h - 1, -1, -1):
		for x in w:
			if img.get_pixel(x, y).a > 0.0:
				low = y
				break
		if low >= 0:
			break
	info["lowest_opaque_row"] = low
	return info


func _v(v: Vector2) -> Array:
	return [snappedf(v.x, 0.01), snappedf(v.y, 0.01)]


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	out_dir = args[0]
	var settle := int(args[1])
	var rays = JSON.parse_string(args[2]) if args.size() > 2 else []
	DirAccess.make_dir_recursive_absolute(out_dir.path_join("frames"))
	create_timer(240.0).timeout.connect(func():
		R["errors"].append("probe did not finish in 240 s (stage %s)" % R["stage"])
		_save()
		quit(3))
	R["godot"] = Engine.get_version_info().string
	var ms: String = ProjectSettings.get_setting("application/run/main_scene", "")
	R["main_scene"] = ms
	R["viewport"] = [ProjectSettings.get_setting("display/window/size/viewport_width"),
					 ProjectSettings.get_setting("display/window/size/viewport_height")]
	if ms == "" or not ResourceLoader.exists(ms):
		R["errors"].append("main scene missing: '%s'" % ms)
		_save()
		quit(0)
		return
	var ps = load(ms)
	if not (ps is PackedScene):
		R["errors"].append("main scene does not load as a PackedScene")
		_save()
		quit(0)
		return
	var scene: Node = ps.instantiate()
	root.add_child(scene)
	# scene tree summary
	var nodes := []
	var tilemaps := []
	var bodies := []
	var sprites := []
	var stack := [scene]
	var order := 0
	while not stack.is_empty():
		var n: Node = stack.pop_front()
		order += 1
		var d := {"path": String(scene.get_path_to(n)), "class": n.get_class(), "order": order}
		if n is Node2D:
			d["pos"] = _v((n as Node2D).global_position)
		if n is CanvasItem:
			d["z"] = (n as CanvasItem).z_index
			d["visible"] = (n as CanvasItem).visible
		if nodes.size() < 400:
			nodes.append(d)
		if n is TileMapLayer:
			var tl := n as TileMapLayer
			tilemaps.append({"path": d["path"], "z": tl.z_index, "order": order, "cells": tl.get_used_cells().size(),
							 "collision": tl.collision_enabled, "physics_layers": tl.tile_set.get_physics_layers_count() if tl.tile_set != null else 0})
		if n is CharacterBody2D:
			bodies.append(n)
		if n is AnimatedSprite2D:
			sprites.append(n)
		var kids := n.get_children()
		for i in range(kids.size() - 1, -1, -1):
			stack.push_front(kids[i])
	R["nodes"] = nodes
	R["tilemap_layers"] = tilemaps
	# SpriteFrames of every AnimatedSprite2D
	var sfs := {}
	for s in sprites:
		var sf: SpriteFrames = s.sprite_frames
		if sf == null or sfs.has(sf.resource_path):
			continue
		var anims := {}
		for a in sf.get_animation_names():
			var fr := []
			for i in sf.get_frame_count(a):
				var info := frame_info(sf.get_frame_texture(a, i), out_dir.path_join("frames/%s__%d.png" % [a, i]))
				info["duration"] = sf.get_frame_duration(a, i)
				info["ms"] = snappedf(1000.0 * sf.get_frame_duration(a, i) / sf.get_animation_speed(a), 0.01) if sf.get_animation_speed(a) > 0 else null
				fr.append(info)
			anims[a] = {"speed": sf.get_animation_speed(a), "loop": sf.get_animation_loop(a), "frames": fr}
		sfs[sf.resource_path if sf.resource_path != "" else "(embedded)"] = anims
	R["sprite_frames"] = sfs
	var b0 := []
	for b in bodies:
		b0.append(_v(b.global_position))
	R["stage"] = "settle"
	_save()
	for i in settle:
		await physics_frame
	# bodies after settling: support and where each sprite frame's lowest opaque row is drawn
	var bl := []
	for k in bodies.size():
		var b: CharacterBody2D = bodies[k]
		var d := {"path": String(scene.get_path_to(b)), "start": b0[k], "end": _v(b.global_position),
				  "velocity": _v(b.velocity), "supported_2px": b.test_move(b.global_transform, Vector2(0, 2))}
		var q := PhysicsRayQueryParameters2D.create(b.global_position, b.global_position + Vector2(0, 10000))
		q.exclude = [b.get_rid()]
		var hit := b.get_world_2d().direct_space_state.intersect_ray(q)
		d["below"] = {"y": snappedf(hit.position.y, 0.01), "collider": String(scene.get_path_to(hit.collider)) if hit.collider is Node else ""} if not hit.is_empty() else null
		var feet := {}
		for spr in b.find_children("*", "AnimatedSprite2D", true, false):
			var sf: SpriteFrames = spr.sprite_frames
			if sf == null:
				continue
			d["sprite"] = {"animation": String(spr.animation), "scale": _v(spr.global_scale), "centered": spr.centered, "offset": _v(spr.offset)}
			for a in sf.get_animation_names():
				var ys := []
				for i in sf.get_frame_count(a):
					var tex: Texture2D = sf.get_frame_texture(a, i)
					var info := frame_info(tex, out_dir.path_join("frames/_feet.png"))
					var low: int = info.get("lowest_opaque_row", -1)
					if low < 0:
						ys.append(null)
						continue
					var size := Vector2(tex.get_width(), tex.get_height())
					var ofs: Vector2 = spr.offset
					if spr.centered:
						ofs -= size / 2.0
					ys.append(snappedf((spr.global_transform * (ofs + Vector2(size.x / 2.0, low + 1))).y, 0.01))
				feet[a] = ys
			break
		d["feet_y"] = feet
		bl.append(d)
	R["bodies"] = bl
	var ct := root.get_canvas_transform()
	R["canvas_transform"] = [ct.x.x, ct.x.y, ct.y.x, ct.y.y, ct.origin.x, ct.origin.y]
	# rays
	var rr := []
	var space := root.get_world_2d().direct_space_state
	for r in rays:
		var q := PhysicsRayQueryParameters2D.create(Vector2(r[0], r[1]), Vector2(r[2], r[3]))
		var hit := space.intersect_ray(q)
		rr.append({"from": [r[0], r[1]], "to": [r[2], r[3]], "hit": not hit.is_empty(),
				   "point": _v(hit.position) if not hit.is_empty() else null,
				   "normal": _v(hit.normal) if not hit.is_empty() else null,
				   "collider": String(scene.get_path_to(hit.collider)) if not hit.is_empty() and hit.collider is Node else ""})
	R["rays"] = rr
	R["stage"] = "done"
	_save()
	quit(0)
