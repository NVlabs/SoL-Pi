# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
extends SceneTree
# gamekit screenshot (public kit): renders the project's main scene with the real renderer and saves the viewport.
#   godot --path GAME --rendering-method gl_compatibility --rendering-driver opengl3 \
#         --script res://__gamekit_shot.gd -- OUT.png FRAMES
# (needs a display; on a headless machine run it under Xvfb)


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var out: String = args[0]
	var frames := int(args[1]) if args.size() > 1 else 60
	create_timer(120.0).timeout.connect(func(): quit(3))
	var ms: String = ProjectSettings.get_setting("application/run/main_scene", "")
	if ms == "" or not ResourceLoader.exists(ms):
		printerr("gamekit-shot: main scene missing")
		quit(2)
		return
	root.add_child(load(ms).instantiate())
	for i in frames:
		await process_frame
	await RenderingServer.frame_post_draw
	var img := root.get_texture().get_image()
	img.save_png(out)
	var ct := root.get_canvas_transform()
	var f := FileAccess.open(out + ".json", FileAccess.WRITE)
	f.store_string(JSON.stringify({"size": [img.get_width(), img.get_height()],
		"canvas_transform": [ct.x.x, ct.x.y, ct.y.x, ct.y.y, ct.origin.x, ct.origin.y],
		"display": DisplayServer.get_name(), "adapter": RenderingServer.get_video_adapter_name(),
		"vendor": RenderingServer.get_video_adapter_vendor(), "godot": Engine.get_version_info().string}))
	f.close()
	print("gamekit-shot: %dx%d | %s | %s | %s" % [img.get_width(), img.get_height(), DisplayServer.get_name(),
		RenderingServer.get_video_adapter_vendor(), RenderingServer.get_video_adapter_name()])
	quit(0)
