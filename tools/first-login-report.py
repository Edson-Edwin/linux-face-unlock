#!/usr/bin/env python3
"""Report the first SDDM face login of one boot using read-only Fedora journal evidence."""
import argparse
import json
import pwd
import re
import subprocess
import sys

HELPER = "/usr/libexec/sddm-helper"
GREETER = "/usr/bin/sddm-greeter-qt6"
MARKER = "FACELOCK_BOOT_V1_FACE_REQUEST"
FIELDS = ("__MONOTONIC_TIMESTAMP", "_TRANSPORT", "_EXE", "_SYSTEMD_UNIT", "_PID",
          "_UID", "_SYSTEMD_OWNER_UID", "_AUDIT_TYPE", "AUDIT_FIELD_OP",
          "AUDIT_FIELD_EXE", "AUDIT_FIELD_RES", "AUDIT_FIELD_GRANTORS", "MESSAGE")


def is_greeter_marker(entry, greeter_uid):
    if entry.get("_EXE") != GREETER or entry.get("MESSAGE") not in (MARKER, "qml: " + MARKER):
        return False
    if greeter_uid is None:
        return False
    if entry.get("_UID") == greeter_uid:
        return True
    return (entry.get("_UID") in (None, "0")
            and entry.get("_SYSTEMD_OWNER_UID") == greeter_uid
            and re.fullmatch(r"session-[a-zA-Z0-9]+\.scope", entry.get("_SYSTEMD_UNIT", "")) is not None)


def first_login(records, greeter_uid):
    """Accept journalctl JSON from one boot in journal order. Return durations in ms."""
    empty = dict(request_to_auth_ms=None, helper_start_to_auth_ms=None,
                 auth_to_session_open_ms=None, auth_to_session_launch_ms=None)
    helper_start = {}
    auth = {}
    opened = {}
    request = None
    request_helper = None
    marker_seen = False
    for entry in records:
        raw_time = entry.get("__MONOTONIC_TIMESTAMP")
        if not isinstance(raw_time, str) or not raw_time.isascii() or not raw_time.isdecimal():
            continue
        timestamp = int(raw_time)
        pid = entry.get("_PID")
        if is_greeter_marker(entry, greeter_uid):
            # Only the first request can represent first-attempt boot latency.
            request = None if marker_seen else timestamp
            marker_seen = True
            request_helper = None
            continue
        if (entry.get("_TRANSPORT") == "audit" and entry.get("_AUDIT_TYPE") == "1100"
                and entry.get("AUDIT_FIELD_OP") == "PAM:authentication"
                and entry.get("AUDIT_FIELD_EXE") == HELPER):
            # Each SDDM auth event consumes the greeter marker, even on a failed
            # attempt or a different helper. Never reuse it on a later login.
            grantors = entry.get("AUDIT_FIELD_GRANTORS", "")
            face = (entry.get("AUDIT_FIELD_RES") == "success" and isinstance(grantors, str)
                    and "pam_howdy" in grantors.split(","))
            if isinstance(pid, str) and pid.isdecimal():
                if face:
                    start = helper_start.get(pid)
                    if request_helper not in (None, pid) or (
                            request is not None and start is not None and request > start):
                        request = None
                    auth[pid] = (timestamp, request, start)
                else:
                    auth.pop(pid, None)
                helper_start.pop(pid, None)
                opened.pop(pid, None)
            request = None
            continue
        if (entry.get("_SYSTEMD_UNIT") != "sddm.service" or entry.get("_EXE") != HELPER
                or entry.get("_UID") != "0" or not isinstance(pid, str) or not pid.isdecimal()):
            continue
        message = entry.get("MESSAGE")
        if not isinstance(message, str):
            continue
        if message.startswith("Detected locale ") and "Qt depends on a UTF-8 locale" in message:
            if request is not None:
                if request_helper is not None:
                    # Concurrent greeter helpers cannot be paired to one click.
                    request = None
                request_helper = pid
            helper_start[pid] = timestamp
            auth.pop(pid, None)
            opened.pop(pid, None)
        elif message.startswith("pam_unix(sddm:session): session opened for user "):
            opened[pid] = timestamp
        elif re.match(r"^Starting (Wayland|X11) user session(?:$|:)", message):
            # The first real desktop launch decides the result, including when it
            # used a password. Later logins must not substitute for that launch.
            if pid not in auth or pid not in opened:
                return empty
            authenticated, marker, start = auth[pid]
            if not authenticated <= opened[pid] <= timestamp:
                return empty
            def duration(first, last):
                return round((last - first) / 1000, 3) if first is not None and first <= last else None
            return dict(request_to_auth_ms=duration(marker, authenticated),
                        helper_start_to_auth_ms=duration(start, authenticated),
                        auth_to_session_open_ms=duration(authenticated, opened[pid]),
                        auth_to_session_launch_ms=duration(authenticated, timestamp))
    return empty


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot", type=int, default=0, help="0 for this boot, -1 for the previous boot")
    args = parser.parse_args()
    if args.boot > 0:
        parser.error("--boot must be 0 or a negative offset")
    try:
        uid = str(pwd.getpwnam("sddm").pw_uid)
    except KeyError:
        uid = None
    command = ["journalctl", "--boot", str(args.boot), "--no-pager", "--output", "json",
               "--output-fields", ",".join(FIELDS), "_SYSTEMD_UNIT=sddm.service", "_EXE=" + HELPER,
               "+", "_TRANSPORT=audit", "_AUDIT_TYPE=1100", "AUDIT_FIELD_EXE=" + HELPER,
               "+", "_EXE=" + GREETER]
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as journal:
            # Consume output even after the first launch so journalctl exits normally.
            rows = (json.loads(line) for line in journal.stdout)
            result = first_login(rows, uid)
            for _ in journal.stdout:
                pass
            if journal.wait() != 0:
                raise OSError()
    except (OSError, ValueError):
        print("Unable to read the selected boot journal.", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result["auth_to_session_launch_ms"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())
