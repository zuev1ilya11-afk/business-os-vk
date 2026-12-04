"""Private capture and integrity verification only. No restore or deployment."""
import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re

import backup
import capture_guard
import discovery
import proof


def capture_path(name):
    proof.need(isinstance(name, str) and
               re.fullmatch(r"capture-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}", name),
               "CAPTURE_NAME_INVALID")
    return capture_guard.OUTPUT / name


def validate_proof(bundle):
    private = backup.read_json(bundle / "private-config.json")
    value = private.get("proof")
    proof.need(isinstance(value, dict) and value.get("version") == 1
               and isinstance(value.get("tables"), list) and value["tables"]
               and isinstance(value.get("globals"), dict),
               "CAPTURE_PROOF_REQUIRED")
    proof.verify_storage(value, private["roots"], backup.read_json(bundle / "inventory.json"))
    return value


def safe_reason(exc):
    value = str(exc) if isinstance(exc, (backup.Stop, discovery.Stop)) else None
    return value if isinstance(value, str) and re.fullmatch(
        r"[A-Z0-9_]{1,80}", value) else "PROTECTION_STOPPED"


def select_profile(root, database):
    p = PurePosixPath(root)
    proof.need(p.is_absolute() and ".." not in p.parts
               and str(p) == root and len(root) <= 4096
               and not any(ord(c) < 32 or ord(c) == 127 for c in root)
               and "\\" not in root
               and re.fullmatch(r"release-[a-z0-9]{1,64}", p.name)
               and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,62}", database),
               "CAPTURE_PROFILE_INVALID")
    discovery.RELEASE = Path(root)
    discovery.PREFIX = "bos-" + p.name
    discovery.DATABASE = database


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    capture = sub.add_parser("capture", help="read-only database capture and private local archives")
    capture.add_argument("release", help="private absolute release directory")
    capture.add_argument("database", help="private database name")
    verify = sub.add_parser("verify", help="check bundle integrity, NOT restore readiness")
    verify.add_argument("capture")
    args = parser.parse_args(argv)
    os.umask(0o077)
    previous = discovery.RELEASE, discovery.PREFIX, discovery.DATABASE
    try:
        if args.mode == "capture":
            select_profile(args.release, args.database)
        bundle = capture_guard.run_capture() if args.mode == "capture" else capture_path(args.capture)
        result = backup.verify(bundle)
        value = validate_proof(bundle)
        result.update(
            status="CAPTURE_COMPLETE" if args.mode == "capture" else "INTEGRITY_VERIFIED",
            capture_id=bundle.name,
            manifest_sha256=backup.hash_file(bundle / "manifest.json")["sha256"],
            table_proofs=len(value["tables"]),
            storage_references=len(value["storage_files"]),
            snapshot_binding="CHECKED_DURING_CAPTURE" if args.mode == "capture" else "NOT_RECHECKED",
            restore="NOT_RUN", independent_copy="NOT_VERIFIED",
            production_deployment=False, disaster_recovery_ready=False,
        )
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print(json.dumps({
            "status": "STOPPED", "reason": safe_reason(exc),
            "production_deployment": False, "disaster_recovery_ready": False,
        }, separators=(",", ":")))
        return 1
    finally:
        discovery.RELEASE, discovery.PREFIX, discovery.DATABASE = previous


if __name__ == "__main__":
    raise SystemExit(main())
