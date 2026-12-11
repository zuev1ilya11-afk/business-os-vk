"""Private snapshot and restore proofs. Never print data or connection strings."""
import json
import re
from pathlib import PurePosixPath

import backup

MAX_ROWS = 100000
MAX_STREAM_ROWS = 5000000
STREAM_METHOD = "sorted_md5_stream_v1"
STREAM_FEATURE = "table_fingerprint_stream_v1"
MAX_TABLES = 256
CANONICAL_SETTINGS = """SET LOCAL timezone='UTC';
SET LOCAL search_path=pg_catalog; SET LOCAL datestyle='ISO,YMD';
SET LOCAL intervalstyle='postgres'; SET LOCAL extra_float_digits=3;
SET LOCAL bytea_output='hex';"""
TABLES_SQL = """SELECT coalesce(json_agg(json_build_object(
 'schema',n.nspname,'table',c.relname) ORDER BY n.nspname,c.relname),'[]'::json)
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind='r' AND n.nspname NOT IN ('pg_catalog','information_schema')
 AND n.nspname !~ '^pg_'
 AND (NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
       AND d.objid=c.oid AND d.deptype='e')
      OR c.oid IN (SELECT unnest(extconfig) FROM pg_extension));"""

GLOBALS_SQL = """SELECT json_build_object(
 'roles',(SELECT md5(coalesce(string_agg((to_jsonb(r)-'oid')::text,E'\\n'
                 ORDER BY rolname),'')) FROM pg_authid r),
 'memberships',(SELECT md5(coalesce(string_agg(json_build_array(
    a.rolname,b.rolname,c.rolname,m.admin_option,m.inherit_option,m.set_option)::text,
    E'\\n' ORDER BY a.rolname,b.rolname,c.rolname),''))
    FROM pg_auth_members m JOIN pg_roles a ON a.oid=m.roleid
    JOIN pg_roles b ON b.oid=m.member JOIN pg_roles c ON c.oid=m.grantor),
 'settings',(SELECT md5(coalesce(string_agg(json_build_array(
    d.datname,r.rolname,s.setconfig)::text,E'\\n'
    ORDER BY coalesce(d.datname,''),coalesce(r.rolname,'')),''))
    FROM pg_db_role_setting s LEFT JOIN pg_database d ON d.oid=s.setdatabase
    LEFT JOIN pg_roles r ON r.oid=s.setrole));"""

STORAGE_SQL = """SELECT coalesce(json_agg(json_build_object(
 'bucket',bucket_id,'name',name,'version',version,'bytes',metadata->>'size')
 ORDER BY id),'[]'::json) FROM storage.objects;"""

DB_PROPERTIES_SQL = """SELECT json_build_object(
 'encoding',pg_encoding_to_char(encoding),'collate',datcollate,
 'ctype',datctype,'provider',datlocprovider,'locale',datlocale)
 FROM pg_database WHERE datname=current_database();"""


def need(condition, code):
    if not condition:
        raise backup.Stop(code)


def identifier(value):
    need(isinstance(value, str) and 0 < len(value) <= 256
         and "\0" not in value, "PROOF_IDENTIFIER_INVALID")
    return '"' + value.replace('"', '""') + '"'


def relative(value, component=False):
    need(isinstance(value, str) and 0 < len(value) <= 4096,
         "STORAGE_PATH_INVALID")
    p = PurePosixPath(value)
    need(not p.is_absolute() and "\\" not in value
         and not any(ord(c) < 32 or ord(c) == 127 for c in value)
         and all(part not in ("", ".", "..") for part in value.split("/"))
         and (not component or len(p.parts) == 1), "STORAGE_PATH_INVALID")
    return value


def storage_paths(rows, env):
    need(isinstance(rows, list) and len(rows) <= MAX_ROWS,
         "STORAGE_PROOF_LIMIT")
    bucket = relative(env.get("GLOBAL_S3_BUCKET"), True)
    tenant = relative(env.get("TENANT_ID"), True)
    separator = "-$v-" if env.get("TUS_USE_FILE_VERSION_SEPARATOR") == "true" else "/"
    result = {}
    for row in rows:
        need(isinstance(row, dict), "STORAGE_METADATA_INVALID")
        name = relative(row.get("name"))
        item_bucket = relative(row.get("bucket"), True)
        version = row.get("version")
        suffix = name + (separator + relative(version, True) if version else "")
        path = "/".join((bucket, tenant, item_bucket, suffix))
        value = row.get("bytes")
        if value is not None:
            need(type(value) is int or (isinstance(value, str)
                 and re.fullmatch(r"[0-9]{1,19}", value)), "STORAGE_SIZE_INVALID")
            value = int(value)
            need(0 <= value < 2**63, "STORAGE_SIZE_INVALID")
        need(path not in result, "STORAGE_DUPLICATE_PATH")
        result[path] = value
    return result


def fingerprint_tables(query, table_fingerprint=None):
    tables = query(TABLES_SQL)
    need(isinstance(tables, list) and 0 < len(tables) <= MAX_TABLES,
         "TABLE_PROOF_LIMIT")
    result, seen = [], set()
    for row in tables:
        need(isinstance(row, dict) and set(row) == {"schema", "table"},
             "TABLE_PROOF_INVALID")
        key = (row["schema"], row["table"])
        need(key not in seen, "TABLE_PROOF_DUPLICATE")
        seen.add(key)
        name = identifier(key[0]) + "." + identifier(key[1])
        sql = ("SELECT json_build_object('count',count(*),'hash',"
               "md5(coalesce(string_agg(h,'' ORDER BY h),''))) FROM "
               "(SELECT md5(to_jsonb(t)::text) h FROM " + name
               + " t LIMIT 100001) hashes;")
        value = (query(sql) if table_fingerprint is None
                 else table_fingerprint(key[0], key[1]))
        maximum = MAX_ROWS if table_fingerprint is None else MAX_STREAM_ROWS
        need(isinstance(value, dict) and type(value.get("count")) is int
             and 0 <= value["count"] <= maximum, "TABLE_PROOF_ROW_LIMIT")
        need(isinstance(value.get("hash"), str)
             and re.fullmatch(r"[a-f0-9]{32}", value["hash"]), "TABLE_PROOF_INVALID")
        result.append({**row, **value})
    return sorted(result, key=lambda x: (x["schema"], x["table"]))


def globals_sql(exclude_role=None):
    if exclude_role is None:
        return GLOBALS_SQL
    need(isinstance(exclude_role, str)
         and re.fullmatch(r"drill_admin_[a-f0-9]{24}", exclude_role),
         "RESTORE_ADMIN_INVALID")
    literal = "'" + exclude_role + "'"
    return (GLOBALS_SQL
            .replace("FROM pg_authid r)", "FROM pg_authid r WHERE r.rolname<>" + literal + ")")
            .replace("c.oid=m.grantor)", "c.oid=m.grantor WHERE a.rolname<>" + literal
                     + " AND b.rolname<>" + literal + ")")
            .replace("r.oid=s.setrole)", "r.oid=s.setrole WHERE r.rolname IS DISTINCT FROM "
                     + literal + ")"))


def fingerprints(query, exclude_role=None, table_fingerprint=None):
    globals_ = query(globals_sql(exclude_role))
    need(isinstance(globals_, dict)
         and set(globals_) == {"roles", "memberships", "settings"}
         and all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{32}", v)
                 for v in globals_.values()), "GLOBAL_PROOF_INVALID")
    properties = query(DB_PROPERTIES_SQL)
    need(isinstance(properties, dict) and set(properties) ==
         {"encoding", "collate", "ctype", "provider", "locale"}, "DATABASE_PROPERTIES_INVALID")
    result = {"tables": fingerprint_tables(query, table_fingerprint), "globals": globals_,
              "database_properties": properties}
    if table_fingerprint is not None:
        result["table_fingerprint_method"] = STREAM_METHOD
    return result


def validate_stream_proof(evidence):
    need(isinstance(evidence, dict) and evidence.get("table_fingerprint_method") == STREAM_METHOD,
         "TABLE_PROOF_METHOD_INVALID")
    return validate_table_rows(evidence.get("tables"), MAX_STREAM_ROWS)


def validate_table_rows(tables, maximum=MAX_ROWS):
    need(isinstance(tables, list) and 0 < len(tables) <= MAX_TABLES, "TABLE_PROOF_LIMIT")
    seen = set()
    for row in tables:
        need(isinstance(row, dict) and set(row) == {"schema", "table", "count", "hash"},
             "TABLE_PROOF_INVALID")
        identifier(row["schema"])
        identifier(row["table"])
        key = (row["schema"], row["table"])
        need(key not in seen, "TABLE_PROOF_DUPLICATE")
        seen.add(key)
        need(type(row["count"]) is int and 0 <= row["count"] <= maximum,
             "TABLE_PROOF_ROW_LIMIT")
        need(isinstance(row["hash"], str) and re.fullmatch(r"[a-f0-9]{32}", row["hash"]),
             "TABLE_PROOF_INVALID")
    return len(tables)


def compare(expected, actual):
    need(isinstance(expected, dict) and isinstance(actual, dict),
         "RESTORE_PROOF_INVALID")
    for field in ("tables", "globals", "database_properties", "table_fingerprint_method"):
        if field in expected:
            need(expected[field] == actual.get(field), "RESTORE_" + field.upper() + "_MISMATCH")
    need("tables" in expected and "globals" in expected, "RESTORE_PROOF_MISSING")


def verify_storage(evidence, roots, inventory):
    need(isinstance(evidence, dict) and isinstance(evidence.get("storage_files"), dict)
         and isinstance(roots, list) and isinstance(inventory, dict),
         "STORAGE_PROOF_INVALID")
    storage = PurePosixPath(evidence.get("storage_root", ""))
    need(storage.is_absolute() and ".." not in storage.parts, "STORAGE_ROOT_INVALID")
    parents = [(i, PurePosixPath(root)) for i, root in enumerate(roots)
               if storage == PurePosixPath(root) or PurePosixPath(root) in storage.parents]
    need(len(parents) == 1, "STORAGE_ROOT_MAPPING_INVALID")
    index, root = parents[0]
    suffix = storage.relative_to(root)
    prefix = "root-" + str(index).zfill(3)
    if str(suffix) != ".":
        prefix += "/" + str(suffix)
    for name, size in evidence["storage_files"].items():
        relative(name)
        record = inventory.get(prefix + "/" + name)
        need(isinstance(record, dict) and record.get("type") == "file"
             and type(record.get("bytes")) is int and record["bytes"] >= 0
             and isinstance(record.get("sha256"), str)
             and re.fullmatch(r"[a-f0-9]{64}", record["sha256"]),
             "STORAGE_REFERENCE_MISSING")
        need(size is None or record["bytes"] == size, "STORAGE_REFERENCE_SIZE_MISMATCH")
    return len(evidence["storage_files"])


def restore_callback(runner, container_id, private):
    """Runs only in the independently guarded, newly created restore container."""
    import drill_db
    import drill_profile
    metadata = private["database"]
    expected = private.get("proof")
    need(isinstance(expected, dict) and expected.get("version") == 1,
         "CAPTURE_PROOF_REQUIRED")
    connection = getattr(runner, "proof_connection", None)
    need(isinstance(connection, dict)
         and connection.get("container_id") == container_id
         and connection.get("database") == metadata["database"],
         "RESTORE_CONNECTION_UNCONFIRMED")
    admin = connection.get("administrator")
    globals_sql(admin)
    profile = drill_profile.build_runtime_profile(metadata)
    db = metadata["database"]
    def query(sql):
        body = "BEGIN READ ONLY;\n" + CANONICAL_SETTINGS + "\n"
        body += sql + "\nROLLBACK;"
        args = drill_db._client(container_id, admin, "psql", db,
               ["-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", body],
               readonly=True, profile=profile)
        try:
            raw = runner(args, timeout=60, limit=32 * backup.MIB)
            return json.loads(raw)
        except backup.Stop:
            raise
        except Exception:
            raise backup.Stop("RESTORE_PROOF_QUERY_FAILED") from None
    compare(expected, fingerprints(query, admin))
    restored_objects = query(STORAGE_SQL)
    need(storage_paths(restored_objects, expected["storage_env"]) ==
         expected["storage_files"], "RESTORE_STORAGE_METADATA_MISMATCH")
    return {"status": "VERIFIED", "tables": "SNAPSHOT_MATCH", "roles": "SNAPSHOT_MATCH",
            "database_properties": "SNAPSHOT_MATCH",
            "storage_metadata": "SNAPSHOT_MATCH",
            "table_count": len(expected["tables"]),
            "storage_objects": len(expected["storage_files"])}
