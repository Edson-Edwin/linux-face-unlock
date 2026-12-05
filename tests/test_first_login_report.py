import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "first_login_report", Path(__file__).resolve().parents[1] / "tools/first-login-report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

UID = "995"
PID = "100"
START = 'Detected locale "C".\nQt depends on a UTF-8 locale, and has switched to "C.UTF-8" instead.'
OPEN = "pam_unix(sddm:session): session opened for user synthetic(uid=1000) by (uid=0)"
LAUNCH = 'Starting Wayland user session: "/example/session"'


def helper(t, message, pid=PID):
    return {"__MONOTONIC_TIMESTAMP": str(t), "_EXE": report.HELPER, "_UID": "0",
            "_SYSTEMD_UNIT": "sddm.service", "_PID": pid, "MESSAGE": message}


def audit(t, grantors="pam_howdy", pid=PID):
    return {"__MONOTONIC_TIMESTAMP": str(t), "_TRANSPORT": "audit", "_AUDIT_TYPE": "1100",
            "AUDIT_FIELD_OP": "PAM:authentication", "AUDIT_FIELD_EXE": report.HELPER,
            "AUDIT_FIELD_RES": "success", "AUDIT_FIELD_GRANTORS": grantors, "_PID": pid}


def marker(t, **changes):
    return {"__MONOTONIC_TIMESTAMP": str(t), "_UID": UID, "_EXE": report.GREETER,
            "MESSAGE": "qml: " + report.MARKER, **changes}


class TestFirstLoginReport(unittest.TestCase):
    def run_events(self, *events):
        return report.first_login(events, UID)

    def test_wayland_and_x11(self):
        for message in (LAUNCH, "Starting X11 user session: /example"):
            self.assertEqual(self.run_events(marker(1000), helper(1250, START),
                                             audit(5000, "pam_env,pam_howdy"),
                                             helper(5125, OPEN), helper(5750, message)),
                             {"request_to_auth_ms": 4, "helper_start_to_auth_ms": 3.75,
                              "auth_to_session_open_ms": .125, "auth_to_session_launch_ms": .75})

    def test_report_missing_marker_and_proxy_separately(self):
        for m in (marker(1, _UID="1000"), marker(1, _EXE="/usr/bin/other"),
                  marker(1, MESSAGE="unrelated " + report.MARKER)):
            r = self.run_events(m, helper(2, "Detected locale warning"), audit(3),
                                helper(4, OPEN), helper(5, LAUNCH))
            self.assertIsNone(r["request_to_auth_ms"])
            self.assertIsNone(r["helper_start_to_auth_ms"])
            self.assertEqual(r["auth_to_session_launch_ms"], .002)

    def test_trusted_greeter_scope(self):
        m = marker(1, _UID="0", _SYSTEMD_UNIT="session-c1.scope", _SYSTEMD_OWNER_UID=UID)
        self.assertTrue(report.is_greeter_marker(m, UID))
        self.assertFalse(report.is_greeter_marker(m, None))
        self.assertFalse(report.is_greeter_marker({**m, "_SYSTEMD_OWNER_UID": "1000"}, UID))

    def test_multiple_greeters_do_not_replace_the_first_request(self):
        r = self.run_events(marker(1), marker(2), helper(3, START), audit(4),
                            helper(5, OPEN), helper(6, LAUNCH))
        self.assertIsNone(r["request_to_auth_ms"])
        self.assertEqual(r["helper_start_to_auth_ms"], .001)

    def test_marker_consumed_by_other_and_failed_auth(self):
        for intervening in (audit(2, "pam_unix", "999"), {**audit(2), "AUDIT_FIELD_RES": "failed"}):
            r = self.run_events(marker(1), intervening, helper(3, START), audit(4),
                                helper(5, OPEN), helper(6, LAUNCH))
            self.assertIsNone(r["request_to_auth_ms"])
            self.assertEqual(r["auth_to_session_launch_ms"], .002)

    def test_overlapping_helpers_do_not_claim_same_click(self):
        r = self.run_events(marker(1), helper(2, START, "22"), helper(3, START),
                            audit(4), helper(5, OPEN), helper(6, LAUNCH))
        self.assertIsNone(r["request_to_auth_ms"])
        self.assertEqual(r["helper_start_to_auth_ms"], .001)

    def test_first_password_launch_cannot_be_replaced_by_later_face(self):
        r = self.run_events(audit(10, "pam_unix"), helper(11, OPEN), helper(12, LAUNCH),
                            audit(20), helper(21, OPEN), helper(22, LAUNCH))
        self.assertTrue(all(v is None for v in r.values()))

    def test_evidence_must_belong_to_same_helper(self):
        for events in ((audit(1, pid="22"), helper(2, OPEN), helper(3, LAUNCH)),
                       (audit(1), helper(2, OPEN, "22"), helper(3, LAUNCH)),
                       (audit(1), helper(2, OPEN), helper(3, LAUNCH, "22")),
                       (audit(1, "other_pam_howdy"), helper(2, OPEN), helper(3, LAUNCH)),
                       ({**audit(1), "_TRANSPORT": "journal"}, helper(2, OPEN), helper(3, LAUNCH)),
                       (audit(1), helper(2, OPEN), {**helper(3, LAUNCH), "_UID": "1000"}),
                       (audit(3), helper(2, OPEN), helper(4, LAUNCH))):
            self.assertTrue(all(v is None for v in self.run_events(*events).values()))


if __name__ == "__main__":
    unittest.main()
