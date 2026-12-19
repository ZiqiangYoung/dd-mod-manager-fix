"""Regression checks for the log assertions, independent of Wine."""

import io
import json
import unittest
from contextlib import redirect_stdout

from tests.integration.fd_range.check import verify


def events(*states: str) -> str:
    lines = []
    for state in states:
        event = {
            "process_scan_ok": True,
            "game_running": state == "game",
            "lease_busy": state == "lease",
            "launch_ready": state == "ready",
        }
        lines.append("[ddfix:fd-range] " + json.dumps(event))
    return "\n".join(lines)


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(io.StringIO()))

    def test_require_helper_only_in_baseline(self):
        launch = "CreateProcessInternalW steam_workshop_helper.exe --status\n"
        verify("baseline", launch * 4)
        with self.assertRaisesRegex(RuntimeError, "control"):
            verify("baseline", "")
        ready = events(*(["ready"] * 6))
        verify("idle", ready)
        with self.assertRaisesRegex(RuntimeError, "unexpected Workshop helper"):
            verify("idle", launch + ready)

    def test_require_ready_state_between_game_and_lease(self):
        verify("scenario", events("ready", "game", "game", "ready", "lease", "ready"))
        with self.assertRaisesRegex(RuntimeError, "Unexpected scenario"):
            verify("scenario", events("ready", "game", "game", "lease", "lease", "ready"))

    def test_requires_consistent_fd_range_events(self):
        ready = events(*(["ready"] * 6))
        with self.assertRaisesRegex(RuntimeError, "Unexpected idle"):
            verify("idle", ready.replace("[ddfix:fd-range]", "[other]"))
        for field in ("process_scan_ok", "launch_ready"):
            with self.subTest(field=field), self.assertRaisesRegex(RuntimeError, "Inconsistent"):
                verify("idle", ready.replace(f'"{field}": true', f'"{field}": false', 1))

    def test_stress_requires_complete_and_stable_samples(self):
        log = "".join(f"sample {i} 1360.0\n" for i in range(2000, 20001, 2000))
        log += "STRESS PASS 20000 samples in 80000 ms"
        verify("stress", log)
        with self.assertRaisesRegex(RuntimeError, "object count"):
            verify("stress", log.replace("sample 20000 1360", "sample 20000 1361"))
        with self.assertRaisesRegex(RuntimeError, "Missing stress samples"):
            verify("stress", "STRESS PASS 20000")
