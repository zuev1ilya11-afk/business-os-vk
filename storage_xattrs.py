"""Read-only, bounded preservation of reviewed Storage metadata attributes."""
import base64
import binascii
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat

import backup

FEATURE = "storage_xattrs_v1"
ALLOWED = frozenset(("user.supabase.cache-control", "user.supabase.content-type"))
MAX_VALUE = 65536
MAX_TOTAL = 16 * 1024 * 1024


def need(condition, reason):
    if not condition:
        raise backup.Stop(reason)


def absolute(value):
    need(isinstance(value, str) and 0 < len(value) <= 4096
         and "\\" not in value and not any(ord(c) < 32 or ord(c) == 127 for c in value),
         "STORAGE_XATTR_PATH_INVALID")
    p = PurePosixPath(value)
    need(p.is_absolute() and p != PurePosixPath("/") and str(p) == value
         and ".." not in p.parts, "STORAGE_XATTR_PATH_INVALID")
    return p


def source(containers):
    """Derive scope from recorded container mounts without consulting host paths."""
    need(isinstance(containers, list), "STORAGE_XATTR_BINDING_INVALID")
    stores = [c for c in containers if isinstance(c, dict)
              and isinstance(c.get("Name"), str) and c["Name"].endswith("-storage")]
    need(len(stores) == 1, "STORAGE_XATTR_BINDING_INVALID")
    c = stores[0]
    config = c.get("Config")
    need(isinstance(config, dict) and isinstance(config.get("Env"), list),
         "STORAGE_XATTR_BINDING_INVALID")
    env = {}
    for item in config["Env"]:
        need(isinstance(item, str) and "=" in item, "STORAGE_XATTR_BINDING_INVALID")
        key, value = item.split("=", 1)
        need(key not in env, "STORAGE_XATTR_BINDING_INVALID")
        env[key] = value
    need(env.get("STORAGE_BACKEND") == "file", "STORAGE_XATTR_BINDING_INVALID")
    target = absolute(env.get("FILE_STORAGE_BACKEND_PATH"))
    mounts = c.get("Mounts")
    need(isinstance(mounts, list), "STORAGE_XATTR_BINDING_INVALID")
    options = []
    for m in mounts:
        need(isinstance(m, dict), "STORAGE_XATTR_BINDING_INVALID")
        dest = absolute(m.get("Destination"))
        if target == dest or dest in target.parents:
            need(m.get("Type") in ("bind", "volume")
                 and (m["Type"] != "volume" or m.get("Driver") == "local"),
                 "STORAGE_XATTR_BINDING_INVALID")
            options.append(absolute(m.get("Source")) / target.relative_to(dest))
    need(len(options) == 1, "STORAGE_XATTR_BINDING_INVALID")
    return options[0]


def _read_file(path, expected, names):
    """Classify via O_PATH before any I/O open; never follow source symlinks."""
    with backup.pinned_read(path, expected, changed="STORAGE_XATTR_SOURCE_CHANGED") as fd:
        before = os.fstat(fd)
        need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
             and not before.st_mode & 0o7000, "STORAGE_XATTR_FILE_UNSAFE")
        need(backup.stable_stat(before) == expected, "STORAGE_XATTR_SOURCE_CHANGED")
        need(sorted(os.listxattr(fd)) == names, "STORAGE_XATTR_SOURCE_CHANGED")
        record = {}
        for name in names:
            value = os.getxattr(fd, name)
            need(len(value) <= MAX_VALUE, "STORAGE_XATTR_VALUE_LIMIT")
            record[name] = {"bytes": len(value), "sha256": hashlib.sha256(value).hexdigest(),
                            "content_b64": base64.b64encode(value).decode("ascii")}
        need(sorted(os.listxattr(fd)) == names
             and backup.stable_stat(os.fstat(fd)) == expected
             and os.fstat(fd).st_nlink == 1, "STORAGE_XATTR_SOURCE_CHANGED")
        backup.safe_path(path)
        need(backup.stable_stat(path.lstat()) == expected, "STORAGE_XATTR_SOURCE_CHANGED")
        return record


def scan(entries, containers):
    """Inspect ALL entries; accept known attributes only under proven Storage."""
    need(all(hasattr(os, n) for n in ("listxattr", "getxattr", "O_PATH")),
         "EXTENDED_ATTRIBUTE_INSPECTION_UNAVAILABLE")
    root, files, total = None, {}, 0
    try:
        for member, (path, expected) in entries.items():
            path = backup.safe_path(path)
            need(backup.stable_stat(path.lstat()) == expected, "STORAGE_XATTR_SOURCE_CHANGED")
            # An empty list still needs the same pinned inode and post-checks:
            # otherwise an addition/replacement during the final scan is lost.
            with backup.pinned_read(path, expected, allow_directory=True,
                                    changed="STORAGE_XATTR_SOURCE_CHANGED") as fd:
                names = sorted(os.listxattr(fd))
            if not names:
                continue
            need(set(names) <= ALLOWED, "EXTENDED_ATTRIBUTES_REQUIRE_REVIEW")
            if root is None:
                root = source(containers)
                need(backup.safe_path(Path(root)).is_dir(), "STORAGE_XATTR_BINDING_INVALID")
            need(root in PurePosixPath(path).parents and stat.S_ISREG(expected[2]),
                 "STORAGE_XATTR_SCOPE_INVALID")
            values = _read_file(path, expected, names)
            total += sum(v["bytes"] for v in values.values())
            need(total <= MAX_TOTAL, "STORAGE_XATTR_TOTAL_LIMIT")
            files[member] = values
    except OSError:
        raise backup.Stop("EXTENDED_ATTRIBUTE_INSPECTION_FAILED") from None
    return {"version": 1, "storage_root": str(root), "files": files} if files else None


def inventory_bindings(inventory):
    need(isinstance(inventory, dict), "STORAGE_XATTR_RECORD_INVALID")
    bindings = {}
    for member, entry in inventory.items():
        need(isinstance(entry, dict), "STORAGE_XATTR_RECORD_INVALID")
        if "storage_xattr_hashes" not in entry:
            continue
        hashes = entry["storage_xattr_hashes"]
        need(entry.get("type") == "file" and isinstance(hashes, dict)
             and 0 < len(hashes) <= len(ALLOWED) and set(hashes) <= ALLOWED
             and all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
                     for v in hashes.values()), "STORAGE_XATTR_INVENTORY_INVALID")
        bindings[member] = hashes
    return bindings


def validate(record, containers, roots, inventory):
    """Validate private metadata and exact archive targets, not a restore claim."""
    need(isinstance(record, dict) and set(record) == {"version", "storage_root", "files"}
         and type(record["version"]) is int and record["version"] == 1,
         "STORAGE_XATTR_RECORD_INVALID")
    root = source(containers)
    need(absolute(record["storage_root"]) == root, "STORAGE_XATTR_BINDING_INVALID")
    need(isinstance(roots, list) and 0 < len(roots) <= backup.MAX_FILES,
         "STORAGE_XATTR_RECORD_INVALID")
    source_roots = [absolute(p) for p in roots]
    need(isinstance(inventory, dict), "STORAGE_XATTR_RECORD_INVALID")
    files = record["files"]
    need(isinstance(files, dict) and 0 < len(files) <= backup.MAX_FILES,
         "STORAGE_XATTR_RECORD_INVALID")
    bindings = inventory_bindings(inventory)
    need(set(files) == set(bindings), "STORAGE_XATTR_COVERAGE_MISMATCH")
    total = count = 0
    for member, values in files.items():
        need(isinstance(member, str) and backup.valid_member(member) and len(member) <= 8192,
             "STORAGE_XATTR_MEMBER_INVALID")
        parts = PurePosixPath(member).parts
        need(re.fullmatch(r"root-[0-9]{3,9}", parts[0]) is not None,
             "STORAGE_XATTR_MEMBER_INVALID")
        index = int(parts[0][5:])
        need(index < len(roots) and parts[0] == "root-" + str(index).zfill(3),
             "STORAGE_XATTR_MEMBER_INVALID")
        path = source_roots[index].joinpath(*parts[1:])
        entry = inventory.get(member)
        need(root in path.parents and isinstance(entry, dict) and entry.get("type") == "file",
             "STORAGE_XATTR_SCOPE_INVALID")
        need(isinstance(values, dict) and 0 < len(values) <= len(ALLOWED)
             and set(values) <= ALLOWED, "STORAGE_XATTR_RECORD_INVALID")
        need(set(values) == set(bindings[member]), "STORAGE_XATTR_COVERAGE_MISMATCH")
        for key, item in values.items():
            need(isinstance(item, dict) and set(item) == {"bytes", "sha256", "content_b64"}
                 and type(item["bytes"]) is int and 0 <= item["bytes"] <= MAX_VALUE
                 and isinstance(item["sha256"], str)
                 and re.fullmatch(r"[a-f0-9]{64}", item["sha256"]) is not None
                 and isinstance(item["content_b64"], str)
                 and len(item["content_b64"]) <= ((MAX_VALUE + 2) // 3) * 4,
                 "STORAGE_XATTR_RECORD_INVALID")
            try:
                raw = base64.b64decode(item["content_b64"], validate=True)
            except (ValueError, binascii.Error):
                raise backup.Stop("STORAGE_XATTR_RECORD_INVALID") from None
            need(len(raw) == item["bytes"]
                 and base64.b64encode(raw).decode("ascii") == item["content_b64"]
                 and hashlib.sha256(raw).hexdigest() == item["sha256"],
                 "STORAGE_XATTR_CONTENT_MISMATCH")
            need(item["sha256"] == bindings[member][key], "STORAGE_XATTR_INVENTORY_MISMATCH")
            total += len(raw)
            count += 1
            need(total <= MAX_TOTAL, "STORAGE_XATTR_TOTAL_LIMIT")
    return len(files), count
