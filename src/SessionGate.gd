# Only the status-probe factory is changed. Launch reservations, timeouts,
# cleanup and all Workshop/Cloud operations remain in the original classes.
extends "res://scripts/services/OriginalSteamSessionGate.gd"

var _standard_probe: Callable
var _manual_check := false

func _init(process_factory: Callable = Callable(), clock: Callable = Callable()):
    super(Callable(self, "_status_factory"), clock)
    _standard_probe = process_factory
    print("[fix-proton-fd-range-overflow] Native session gate installed")

func retry_status() -> void:
    # An explicit Retry in the UI can still run a one-shot official check.
    _manual_check = true
    super.retry_status()

func _status_factory() -> RefCounted:
    if _manual_check and _standard_probe.is_valid():
        _manual_check = false
        return _standard_probe.call()
    return LocalProbe.new()

class LocalProbe extends RefCounted:
    signal event_received(event: Dictionary)
    signal exited(exit_code: int)

    const SCAN_OK := 1
    const GAME := 2
    const BUSY := 4
    const ASSOCIATED := 8
    const APP_RUNNING := 16
    const CLIENT_KNOWN := 32
    const CLIENT_RUNNING := 64
    const LOCK_KNOWN := 128

    var pending := false

    func start(request: Dictionary) -> bool:
        pending = request.get("op") == "status"
        return pending

    func get_last_error() -> String:
        return "Unsupported status request."

    func shutdown() -> void:
        pending = false

    func poll(_delta: float) -> void:
        if not pending:
            return
        pending = false
        var bits: int = 0
        if ClassDB.class_exists(&"ProtonFDProbe"):
            var value: Variant = ClassDB.class_call_static(&"ProtonFDProbe", &"read_flags")
            if value is int:
                bits = value
        var ok: bool = (bits & SCAN_OK) != 0 and (bits & LOCK_KNOWN) != 0 and (bits & CLIENT_KNOWN) != 0
        var game: bool = (bits & GAME) != 0
        var busy: bool = (bits & BUSY) != 0
        var reason := ""
        if not ok:
            reason = "Native status could not be verified. Check fix-proton-fd-range-overflow and retry."
        elif game:
            reason = "Darkest Dungeon is running. Close the game to resume Steam operations; Mod Manager can stay open."
        elif busy:
            reason = "Another Steam helper is active. Wait for it to finish."
        var event := {
            "v": 2, "event": "status", "request_id": "status",
            "process_scan_ok": ok, "game_running": game, "lease_busy": busy,
            "manager_steam_associated": (bits & ASSOCIATED) != 0,
            "steam_app_running": (bits & APP_RUNNING) != 0,
            "steam_client_running": (bits & CLIENT_RUNNING) != 0 if (bits & CLIENT_KNOWN) != 0 else null,
            "launch_ready": ok and not game and not busy, "reason": reason
        }
        if OS.has_environment("PROTON_FD_RANGE_TRACE"):
            print("[fix-proton-fd-range-overflow] ", JSON.stringify(event))
        event_received.emit(event)
        exited.emit(0)
