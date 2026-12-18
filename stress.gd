extends SceneTree
# Test-only. Intentionally uses a separate Godot scene tree without loading a save.
func _initialize() -> void:
    _exercise.call_deferred()

func _exercise() -> void:
    # Allow autoloads to finish and release resources before shutdown.
    await create_timer(2.0).timeout
    var gate_script: Script = load("res://scripts/services/SteamSessionGate.gd")
    var gate: RefCounted = gate_script.new()
    var count := 0
    var first: Dictionary
    var start := Time.get_ticks_msec()
    for i in range(20000):
        var probe: RefCounted = gate.call("_status_factory")
        var events: Array = []
        probe.connect("event_received", func(e): events.append(e))
        probe.connect("exited", func(exit_code): events.append(exit_code))
        if not probe.call("start", {"op": "status", "v": 2, "request_id": "status"}):
            quit(10)
            return
        probe.call("poll", 0.1)
        probe.call("poll", 0.1)
        if events.size() != 2 or events[1] != 0 or not events[0].get("launch_ready", false):
            printerr("bad probe ", events)
            quit(11)
            return
        if i == 0:
            first = events[0]
        if first != events[0]:
            quit(12)
            return
        count += 1
        if count % 2000 == 0:
            print("sample ", count, " ", Performance.get_monitor(Performance.OBJECT_COUNT))
    gate.call("shutdown")
    gate = null
    await create_timer(1.0).timeout
    print("STRESS PASS ", count, " samples in ", Time.get_ticks_msec() - start, " ms")
    quit(0)
