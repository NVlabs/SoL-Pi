# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
@tool
extends EditorScenePostImport
# kit.glb post-import (pinned in kit.glb.import): LOD switch distances per prop from res://kit_lods.json (written by
# outputs/export_kit.py: {"<P>": [d1, d2], ...}): <P> (LOD0) drawn up to d1, <P>_LOD1 from d1 to d2, <P>_LOD2 beyond.
const LOD_SUFFIXES := ["_LOD1", "_LOD2"]


func _post_import(scene: Node) -> Object:
	var lods = JSON.parse_string(FileAccess.get_file_as_string("res://kit_lods.json"))
	if lods == null:
		push_error("kit_import: res://kit_lods.json missing or not JSON")
		return scene
	for n in lods:
		var d: Array = lods[n]
		var p := scene.find_child(n, true, false) as GeometryInstance3D
		if p == null:
			push_error("kit_import: no node " + n)
			continue
		p.visibility_range_begin = 0.0
		p.visibility_range_end = d[0]
		for i in LOD_SUFFIXES.size():
			var l := p.find_child(n + LOD_SUFFIXES[i], false, false) as GeometryInstance3D
			if l == null:
				continue
			l.visibility_range_begin = d[i]
			l.visibility_range_end = d[i + 1] if i + 1 < d.size() else 0.0
	return scene
