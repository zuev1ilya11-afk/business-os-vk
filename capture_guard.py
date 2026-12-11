"""Narrow protection adapter; no deployment or changes to live business data."""
import copy
from contextlib import ExitStack
import json
import os
from pathlib import Path, PurePosixPath
import re

import backup
import discovery
import proof
import container_config
import storage_xattrs

PROFILE_BUILD = "a6b5d500da608c0850a0"
PROFILE_BUILD_SHA = "d43d313392906f6c8ac5f915479f26200995e3b603ef9eda3ac7b7aa56275c10"
OUTPUT = Path("/root/bos-protection")
CONFIG_SQL = """BEGIN READ ONLY; SET LOCAL statement_timeout='5s';
SELECT json_build_object('data_directory',current_setting('data_directory'),
 'files',(SELECT json_agg(filename ORDER BY filename) FROM (
    SELECT setting AS filename FROM pg_settings
    WHERE name IN ('config_file','hba_file','ident_file')
    UNION SELECT sourcefile FROM pg_file_settings WHERE sourcefile IS NOT NULL) p),
 'tablespaces',(SELECT coalesce(json_agg(pg_tablespace_location(oid)),'[]'::json)
    FROM pg_tablespace WHERE pg_tablespace_location(oid)<>''));
ROLLBACK;"""


def need(condition, reason):
    if not condition:
        raise backup.Stop(reason)


def verify_frontend(root, expected=PROFILE_BUILD_SHA):
    path = backup.safe_path(Path(root) / "web/build-version.js")
    need(path.is_file() and path.stat().st_nlink == 1, "FRONTEND_FILE_UNSAFE")
    need(backup.hash_file(path)["sha256"] == expected, "FRONTEND_PROFILE_CHANGED")


def container(layout, role):
    selected = [c for c in layout["containers"]
                if c.get("Name") == "/" + discovery.PREFIX + "-" + role]
    need(len(selected) == 1, "PROFILE_CONTAINER_AMBIGUOUS")
    return selected[0]


def posix(value):
    need(isinstance(value, str) and 0 < len(value) <= 4096
         and not any(ord(c) < 32 for c in value) and "\\" not in value,
         "CONFIG_PATH_INVALID")
    p = PurePosixPath(value)
    need(p.is_absolute() and p != PurePosixPath("/")
         and ".." not in p.parts, "CONFIG_PATH_INVALID")
    return p


def host_path(path, mounts):
    options = [(src, target, directory) for src, target, directory in mounts
               if src is not None and (path == target or (directory and target in path.parents))]
    need(len(options) == 1, "CONFIG_PATH_UNMAPPED")
    src, target, directory = options[0]
    return src / path.relative_to(target) if directory else src


def enrich_config(layout, query):
    """Archive proven static config, never an entire database/tablespace tree."""
    data = query(CONFIG_SQL)
    need(isinstance(data, dict) and set(data) == {"data_directory", "files", "tablespaces"},
         "CONFIG_METADATA_INVALID")
    need(isinstance(data["files"], list) and 1 <= len(data["files"]) <= 256
         and isinstance(data["tablespaces"], list) and len(data["tablespaces"]) <= 128,
         "CONFIG_METADATA_LIMIT")
    live = [posix(data["data_directory"]), *[posix(p) for p in data["tablespaces"]]]
    db = container(layout, "db")
    mapped = discovery.mounts(db)
    live_sources = [backup.safe_path(host_path(p, mapped)) for p in live]
    need(all(p.is_dir() for p in live_sources), "DATABASE_DATA_MAPPING_INVALID")
    roots = set(Path(p) for p in layout["roots"])
    added_files = set()
    container_paths = set()
    for name in data["files"]:
        target = posix(name)
        mapped_config = any(src is not None and
                            (target == mount or (directory and mount in target.parents))
                            for src, mount, directory in mapped)
        if not mapped_config:
            need(str(target) in container_config.ALLOWED_PATHS, "CONFIG_PATH_UNMAPPED")
            container_paths.add(str(target))
            continue
        path = backup.safe_path(host_path(target, mapped))
        need(path.is_file() and path.stat().st_nlink == 1, "CONFIG_FILE_UNSAFE")
        added_files.add(path)
    config_mounts = [m for m in db["Mounts"]
                     if m.get("Destination") == "/etc/postgresql-custom"]
    need(len(config_mounts) == 1, "CONFIG_VOLUME_REQUIRED")
    m = config_mounts[0]
    need(m.get("Type") == "volume" and m.get("Driver") == "local"
         and m.get("Name") == discovery.PREFIX + "-db-config", "CONFIG_VOLUME_CHANGED")
    target = posix(m["Destination"])
    need(not any(backup.overlaps(target, p) for p in live), "CONFIG_VOLUME_CONTAINS_DATABASE")
    directory = backup.safe_path(Path(m["Source"]))
    need(directory.is_dir() and not any(backup.overlaps(directory, p) for p in live_sources),
         "CONFIG_VOLUME_CONTAINS_DATABASE")
    roots.add(directory)
    roots.update(added_files)
    roots = sorted(p for p in roots if not any(p != q and q in p.parents for q in roots))
    for p in roots:
        if p.is_dir():
            need(not any(backup.overlaps(p, q) for q in live_sources),
                 "DATABASE_DIRECTORY_ARCHIVE_FORBIDDEN")
        elif any(q in p.parents for q in live_sources):
            need(p in added_files, "UNPROVEN_DATABASE_FILE")
    result = copy.copy(layout)
    result["roots"] = roots
    result["container_config_paths"] = sorted(container_paths)
    result["database_data_sources"] = sorted(str(p) for p in live_sources)
    result["protected"] = sorted(set(Path(p) for p in layout.get("protected", []))
                                 | set(live_sources))
    return result


def storage_source(layout):
    c = container(layout, "storage")
    env = discovery.environment(c)
    need(env.get("STORAGE_BACKEND") == "file", "STORAGE_BACKEND_UNSUPPORTED")
    path = host_path(posix(env.get("FILE_STORAGE_BACKEND_PATH")), discovery.mounts(c))
    path = backup.safe_path(path)
    need(path.is_dir(), "STORAGE_SOURCE_INVALID")
    return path


class SnapshotRunner:
    def __init__(self, base, snapshot, close):
        need(isinstance(snapshot, str)
             and re.fullmatch(r"[a-fA-F0-9]+-[a-fA-F0-9]+-[0-9]+", snapshot),
             "SNAPSHOT_ID_INVALID")
        self.base, self.snapshot, self.close = base, snapshot, close

    def __call__(self, args, **kwargs):
        return self.base(args, **kwargs)

    def write(self, args, path, **kwargs):
        if "pg_dump" in args:
            need(not any(a.startswith("--snapshot") for a in args), "SNAPSHOT_ALREADY_SET")
            args = list(args)
            args.append("--snapshot=" + self.snapshot)
            try:
                return self.base.write(args, path, **kwargs)
            finally:
                self.close()
        return self.base.write(args, path, **kwargs)


def json_query(runner, layout, sql, *, limit=32 * backup.MIB):
    args = discovery.db_command(layout, "psql",
            ["-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", layout["database"], "-c", sql], 90)
    try:
        return json.loads(runner(args, timeout=100, limit=limit))
    except (backup.Stop, discovery.Stop):
        raise
    except (ValueError, UnicodeError, TypeError):
        raise backup.Stop("PRIVATE_METADATA_INVALID") from None


def discover_current(runner):
    verify_frontend(discovery.RELEASE)
    previous = discovery.BUILD
    try:
        discovery.BUILD = PROFILE_BUILD
        layout = discovery.discover(runner)
    finally:
        discovery.BUILD = previous
    return enrich_config(layout, lambda sql: json_query(runner, layout, sql))


def check_attributes(entries, containers=()):
    # Preserve only the reviewed Storage attributes; all other xattrs/ACLs stop.
    return storage_xattrs.scan(entries, list(containers))


def snapshot_client(layout, runner):
    from snapshot import Snapshot
    need(isinstance(runner, backup.LocalDocker), "CAPTURE_TRANSPORT_UNSUPPORTED")
    args = discovery.db_command(layout, "psql",
           ["-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", layout["database"]], 1200)
    args.insert(1, "-i")
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCKER_")}
    return Snapshot([runner.binary, "--host=unix:///var/run/docker.sock", *args],
                    layout["database"], env=env, data_paths=layout.get("database_data_sources"))


def capture_with_snapshot(layout, output, runner, *, session_factory=None, discover_again=None):
    """Capture one snapshot; keep proofs private and partial on every failure."""
    verify_frontend(layout["release"])
    need(layout["build"] == PROFILE_BUILD, "CAPTURE_PROFILE_CHANGED")
    baseline = backup.inventory([Path(p) for p in layout["roots"]])
    attributes = check_attributes(baseline, layout["containers"])
    store = container(layout, "storage")
    env = discovery.environment(store)
    need(env.get("STORAGE_BACKEND") == "file", "STORAGE_BACKEND_UNSUPPORTED")
    storage_env = {key: env.get(key) for key in
                   ("GLOBAL_S3_BUCKET", "TENANT_ID", "TUS_USE_FILE_VERSION_SEPARATOR")}
    factory = session_factory or (lambda: snapshot_client(layout, runner))
    config_paths = layout.get("container_config_paths", [])
    with ExitStack() as stack:
        config_lease = (stack.enter_context(container_config.Lease(
            container(layout, "db"), config_paths, runner)) if config_paths else None)
        tx = stack.enter_context(factory())
        evidence = {"version": 1, "snapshot": tx.snapshot,
                    **proof.fingerprints(tx.query,
                                         table_fingerprint=getattr(tx, "fingerprint_table", None)),
                    "storage_root": str(storage_source(layout)),
                    "storage_env": storage_env,
                    "storage_files": proof.storage_paths(tx.query(proof.STORAGE_SQL), storage_env)}
        wrapped = SnapshotRunner(runner, tx.snapshot, tx.close)
        def finish(captured_layout, metadata, inventory, partial):
            need(backup.inventory([Path(p) for p in captured_layout["roots"]]) == baseline,
                 "SNAPSHOT_FILES_CHANGED")
            need(check_attributes(baseline, captured_layout["containers"]) == attributes,
                 "STORAGE_XATTR_SOURCE_CHANGED")
            current = json_query(runner, layout,
                     "BEGIN READ ONLY;" + proof.CANONICAL_SETTINGS + proof.GLOBALS_SQL + "ROLLBACK;")
            need(current == evidence["globals"], "GLOBAL_CATALOG_CHANGED")
            proof.verify_storage(evidence, [str(p) for p in captured_layout["roots"]], inventory)
            verify_frontend(captured_layout["release"])
            if config_lease is not None:
                evidence["container_config"] = config_lease.verify()
            return evidence
        return backup.capture(layout, output, wrapped, evidence_provider=finish,
                              discover_again=discover_again or discover_current)


def run_capture():
    need(os.name == "posix" and os.geteuid() == 0, "LINUX_ROOT_REQUIRED")
    runner = backup.LocalDocker()
    return capture_with_snapshot(discover_current(runner), OUTPUT, runner)
