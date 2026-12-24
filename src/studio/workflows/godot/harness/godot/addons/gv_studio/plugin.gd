# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
@tool
extends EditorPlugin
# Godot Studio: resident headless editor import. Listens on 127.0.0.1:$GVS_EDITOR_PORT, one client, JSON lines:
#   {"cmd": "ping"} | {"cmd": "import", "reimport": [res paths]} | {"cmd": "quit"}
# import = filesystem scan (new / changed files are imported by the editor as usual), then reimport_files() of the
# listed paths the scan did not reimport (changed .import settings, post-import script or its data). Prints
# GVS_MARK <n> around each request so the studio can cut the editor log per request.
var srv := TCPServer.new()
var peer: StreamPeerTCP
var buf := ""
var busy := false
var got := PackedStringArray()
var n := 0


func _enter_tree() -> void:
	var port := int(OS.get_environment("GVS_EDITOR_PORT"))
	if port <= 0:
		return
	var err := srv.listen(port, "127.0.0.1")
	EditorInterface.get_resource_filesystem().resources_reimported.connect(_on_reimported)
	print("GVS_EDITOR_LISTEN ", port, " err=", err)


func _on_reimported(r: PackedStringArray) -> void:
	got.append_array(r)


func _process(_d: float) -> void:
	if not srv.is_listening():
		return
	if peer == null and srv.is_connection_available():
		peer = srv.take_connection()
	if peer == null or busy:
		return
	peer.poll()
	var k := peer.get_available_bytes()
	if k > 0:
		buf += peer.get_utf8_string(k)
	var i := buf.find("\n")
	if i >= 0:
		var line := buf.substr(0, i)
		buf = buf.substr(i + 1)
		busy = true
		_handle(JSON.parse_string(line))


func _reply(r: Dictionary, t0: int) -> void:
	r["us"] = Time.get_ticks_usec() - t0
	peer.put_data((JSON.stringify(r) + "\n").to_utf8_buffer())
	busy = false


func _handle(c) -> void:
	var t0 := Time.get_ticks_usec()
	var r := {"cmd": c.get("cmd", "")}
	n += 1
	print("GVS_MARK ", n, " begin")
	match r["cmd"]:
		"import":
			var fs := EditorInterface.get_resource_filesystem()
			got.clear()
			var tree := get_tree()
			while fs.is_scanning():
				await tree.process_frame
			fs.scan()
			for f in 3:
				await tree.process_frame
			var waited := 0
			while fs.is_scanning():
				await tree.process_frame
				waited += 1
			for f in 3:
				await tree.process_frame
			var todo := PackedStringArray()
			for p in c.get("reimport", []):
				if not got.has(p) and FileAccess.file_exists(p):
					todo.append(p)
			if todo.size() > 0:
				fs.reimport_files(todo)
				for f in 2:
					await tree.process_frame
			r["scan_reimported"] = got.duplicate()
			r["forced"] = todo
		"quit":
			print("GVS_MARK ", n, " end")
			_reply(r, t0)
			EditorInterface.get_base_control().get_tree().quit()
			return
	print("GVS_MARK ", n, " end")
	_reply(r, t0)
