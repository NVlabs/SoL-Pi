# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
extends SceneTree
# Godot Studio: resident preview viewer (display: Xvfb + llvmpipe, gl_compatibility). usage:
#   godot --path STAGE --rendering-method gl_compatibility --rendering-driver opengl3 --resolution 960x540
#         -s res://_gvs/view.gd -- PORT
# One client over TCP 127.0.0.1:PORT, JSON lines: {"cmd": "ping"} | {"cmd": "look", "scene": "res://...",
# "out": DIR, "cams": [names]} | {"cmd": "quit"}.
# look = load the preview scene fresh from disk (CACHE_MODE_IGNORE_DEEP: the kit and its imported resources too),
# render each camera exactly like the checker's capture (make_current, 12 frames, frame_post_draw) -> DIR/<cam>.png,
# dump the Kit like the checker's dump (class, position, visibility, LOD ranges, triangles, materials, collision
# shapes, AABB) -> DIR/dump.json, free the scene.
var srv := TCPServer.new()
var peer: StreamPeerTCP
var buf := ""
var busy := false


func _initialize() -> void:
	var port := int(OS.get_cmdline_user_args()[0])
	var err := srv.listen(port, "127.0.0.1")
	print("GVS_VIEW_LISTEN ", port, " err=", err)


func _process(_d) -> bool:
	if peer == null and srv.is_connection_available():
		peer = srv.take_connection()
	if peer == null or busy:
		return false
	peer.poll()
	var n := peer.get_available_bytes()
	if n > 0:
		buf += peer.get_utf8_string(n)
	var i := buf.find("\n")
	if i >= 0:
		var line := buf.substr(0, i)
		buf = buf.substr(i + 1)
		busy = true
		_handle(JSON.parse_string(line))
	return false


func _reply(r: Dictionary, t0: int) -> void:
	r["us"] = Time.get_ticks_usec() - t0
	peer.put_data((JSON.stringify(r) + "\n").to_utf8_buffer())
	busy = false


func _handle(c) -> void:
	var t0 := Time.get_ticks_usec()
	var r := {"cmd": c.get("cmd", "")}
	match r["cmd"]:
		"look":
			var ps = ResourceLoader.load(c["scene"], "", ResourceLoader.CACHE_MODE_IGNORE_DEEP)
			if ps == null:
				r["error"] = c["scene"] + " does not load"
				_reply(r, t0)
				return
			var s: Node = ps.instantiate()
			root.add_child(s)
			var kit := s.get_node_or_null("Kit")
			r["kit"] = kit != null
			var shots := {}
			for cn in c.get("cams", []):
				var cam := s.get_node_or_null(cn) as Camera3D
				if cam == null:
					shots[cn] = null
					continue
				cam.make_current()
				for i in 12:
					await process_frame
				await RenderingServer.frame_post_draw
				var p: String = c["out"] + "/" + cn + ".png"
				root.get_viewport().get_texture().get_image().save_png(p)
				shots[cn] = p
			r["shots"] = shots
			if kit:
				var nodes := []
				_walk(kit, kit, nodes)
				var f := FileAccess.open(c["out"] + "/dump.json", FileAccess.WRITE)
				f.store_string(JSON.stringify({"nodes": nodes}))
				f.close()
				r["nodes"] = nodes.size()
			root.remove_child(s)
			s.free()
		"quit":
			_reply(r, t0)
			quit()
			return
	_reply(r, t0)


func _v(v: Vector3) -> Array:
	return [v.x, v.y, v.z]


func _mat(m: Material):
	if m == null:
		return null
	var d := {"class": m.get_class()}
	if m is BaseMaterial3D:
		var b := m as BaseMaterial3D
		var c := b.albedo_color.srgb_to_linear()
		d["albedo_linear"] = [c.r, c.g, c.b]
		d["albedo_tex"] = b.albedo_texture != null
		d["roughness"] = b.roughness
		d["metallic"] = b.metallic
		d["rough_tex"] = b.roughness_texture != null
		d["metal_tex"] = b.metallic_texture != null
		d["normal_map"] = b.normal_enabled and b.normal_texture != null
		d["emission"] = b.emission_enabled and b.emission_energy_multiplier > 0.0 and b.emission != Color.BLACK
		d["transparency"] = b.transparency
	return d


func _walk(n: Node, kit: Node, acc: Array) -> void:
	var d := {"path": str(kit.get_path_to(n)), "name": str(n.name), "class": n.get_class()}
	if n is Node3D:
		d["pos"] = _v((n as Node3D).global_position)
		d["visible"] = (n as Node3D).is_visible_in_tree()
		d["scale"] = _v((n as Node3D).global_transform.basis.get_scale())
	if n is GeometryInstance3D:
		var gi := n as GeometryInstance3D
		d["range"] = [gi.visibility_range_begin, gi.visibility_range_end]
	if n is MeshInstance3D and (n as MeshInstance3D).mesh != null:
		var mi := n as MeshInstance3D
		var tris := 0
		var mats := []
		for i in mi.mesh.get_surface_count():
			var arr := mi.mesh.surface_get_arrays(i)
			var idx = arr[Mesh.ARRAY_INDEX]
			tris += (idx.size() if idx != null and idx.size() > 0 else arr[Mesh.ARRAY_VERTEX].size()) / 3
			mats.append(_mat(mi.get_active_material(i)))
		d["tris"] = tris
		d["materials"] = mats
		var ab := mi.global_transform * mi.get_aabb()
		d["aabb"] = [_v(ab.position), _v(ab.end)]
	if n is CollisionShape3D:
		var cs := n as CollisionShape3D
		d["shape"] = cs.shape.get_class() if cs.shape else null
		d["body"] = n.get_parent().get_class() if n.get_parent() else null
		d["disabled"] = cs.disabled
	acc.append(d)
	for ch in n.get_children():
		_walk(ch, kit, acc)
