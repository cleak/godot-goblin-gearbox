extends Node2D
## The script of probe_scene.tscn: a scene of this project with nothing wrong in it, for
## the suites that list and validate one. It compiles, it attaches, the node path it stores
## leads to a node, and the scene's one connection finds its method here.

@export var status_path: NodePath

var ticks: int = 0


func _on_tick_timeout() -> void:
	ticks += 1
