"""Bounded owned psql process holding one read-only exported snapshot."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import threading
import uuid

import backup
import proof


class Snapshot:
    def __init__(self, command, expected_database, *, timeout=60, limit=32 * backup.MIB,
                 env=None, data_paths=None):
        proof.need(isinstance(command, list) and command
                   and all(isinstance(s, str) and "\0" not in s for s in command),
                   "SNAPSHOT_COMMAND_INVALID")
        proof.need(isinstance(expected_database, str)
                   and re.fullmatch(r"[A-Za-z0-9_-]{1,63}", expected_database),
                   "SNAPSHOT_DATABASE_INVALID")
        self.command, self.database = command, expected_database
        self.timeout, self.limit = timeout, limit
        self.env = env
        self.process = None
        self.snapshot = None
        self.rows = queue.Queue(maxsize=2)
        self.errors = bytearray()
        self.bad = threading.Event()
        self.closed = False
        self.awaiting = False
        self.stream = None
        self.failure = None
        self.data_paths = tuple(data_paths) if data_paths is not None else None

    def _emit(self, row):
        try:
            self.rows.put_nowait(row)
        except queue.Full:
            self.bad.set()
            if self.process.poll() is None:
                self.process.kill()

    def _stdout(self):
        try:
            while True:
                # This read may start while idle, before the next request's
                # mode exists. A fixed cap avoids truncating its normal JSON
                # with a stale stream cap. Validate stream frames after read.
                row = self.process.stdout.readline(self.limit + 1)
                if not row:
                    if self.awaiting:
                        self.bad.set()
                        self.failure = ("TABLE_PROOF_STREAM_INCOMPLETE" if self.stream is not None
                                        else "SNAPSHOT_PROCESS_FAILED")
                    self._emit(None)
                    return
                if len(row) > self.limit:
                    raise backup.Stop("SNAPSHOT_RESPONSE_LIMIT")
                proof.need(self.awaiting, "SNAPSHOT_UNEXPECTED_OUTPUT")
                state = self.stream
                if state is not None:
                    row = self._table_row(row, state)
                    if row is None:
                        continue
                self.awaiting = False
                self._emit(row)
        except (OSError, ValueError, backup.Stop) as exc:
            self.failure = getattr(exc, "reason_code", None)
            self.bad.set()
            self._emit(None)

    def _table_row(self, row, state):
        proof.need(len(row) <= 256, "TABLE_PROOF_STREAM_INVALID")
        if row == b"\n" or re.fullmatch(rb"[a-f0-9]{32}\n", row):
            state["count"] += 1
            proof.need(state["count"] <= state["limit"], "TABLE_PROOF_ROW_LIMIT")
            # psql emits an empty field for SQL NULL. Legacy string_agg ignores
            # null hashes while count(*) still includes their rows.
            if row != b"\n":
                state["digest"].update(row[:-1])
            return None
        try:
            value = json.loads(row)
        except (ValueError, UnicodeError):
            raise backup.Stop("TABLE_PROOF_STREAM_INVALID") from None
        proof.need(isinstance(value, dict) and set(value) == {"bos_table_end", "count"}
                   and value["bos_table_end"] == state["token"]
                   and type(value["count"]) is int
                   and value["count"] == state["count"], "TABLE_PROOF_STREAM_INVALID")
        return json.dumps({"count": state["count"], "hash": state["digest"].hexdigest()}).encode()

    def _stderr(self):
        try:
            while True:
                data = self.process.stderr.read1(4096)
                if not data:
                    return
                if len(self.errors) < 8192:
                    self.errors.extend(data[:8192-len(self.errors)])
                self.bad.set()
        except (OSError, ValueError):
            self.bad.set()

    def _request(self, sql):
        proof.need(not self.closed and not self.awaiting and not self.bad.is_set()
                   and len(sql.encode("utf-8")) <= 16384,
                   "SNAPSHOT_REQUEST_INVALID")
        self.awaiting = True
        try:
            self.process.stdin.write((sql.rstrip() + "\n").encode())
            self.process.stdin.flush()
            row = self.rows.get(timeout=self.timeout)
        except queue.Empty:
            self.bad.set()
            raise backup.Stop("SNAPSHOT_QUERY_TIMEOUT") from None
        except (BrokenPipeError, OSError, ValueError):
            raise backup.Stop("SNAPSHOT_PROCESS_FAILED") from None
        if row is None or self.bad.is_set():
            if self.failure:
                raise backup.Stop(self.failure)
            raise backup.Stop(backup.command_failure(self.command, 1, bytes(self.errors)))
        try:
            return json.loads(row.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise backup.Stop("SNAPSHOT_RESPONSE_INVALID") from None

    def __enter__(self):
        try:
            self.process = subprocess.Popen(
                self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=self.env, start_new_session=True)
            self.readers = [threading.Thread(target=fn, daemon=True)
                            for fn in (self._stdout, self._stderr)]
            for thread in self.readers:
                thread.start()
            value = self._request(
                "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n"
                + proof.CANONICAL_SETTINGS
                + "\nSET LOCAL statement_timeout='60s';"
                " SET LOCAL idle_in_transaction_session_timeout='15min';\n"
                "SELECT json_build_object('snapshot',pg_export_snapshot(),"
                "'database',current_database(),"
                "'readonly',current_setting('transaction_read_only')='on');")
            proof.need(isinstance(value, dict) and value.get("database") == self.database
                       and value.get("readonly") is True
                       and isinstance(value.get("snapshot"), str)
                       and re.fullmatch(r"[a-fA-F0-9]+-[a-fA-F0-9]+-[0-9]+", value["snapshot"]),
                       "SNAPSHOT_EXPORT_UNCONFIRMED")
            self.snapshot = value["snapshot"]
            return self
        except BaseException:
            self.close(check=False)
            raise

    def query(self, sql):
        proof.need(isinstance(sql, str) and sql.lstrip().upper().startswith("SELECT "),
                   "SNAPSHOT_QUERY_NOT_SELECT")
        return self._request(sql)

    def fingerprint_table(self, schema, table):
        proof.need(self.snapshot is not None and not self.closed and self.stream is None,
                   "TABLE_PROOF_SESSION_INVALID")
        proof.need(isinstance(self.data_paths, (tuple, list)) and 0 < len(self.data_paths) <= 129,
                   "TABLE_PROOF_CAPACITY_UNVERIFIED")
        for value in self.data_paths:
            path = backup.safe_path(Path(value))
            proof.need(path.is_dir() and path.parent != path, "TABLE_PROOF_CAPACITY_UNVERIFIED")
            proof.need(backup.shutil.disk_usage(path).free >= 512 * backup.MIB + backup.RESERVE,
                       "TABLE_PROOF_INSUFFICIENT_SPACE")
        for value in (schema, table):
            proof.need(isinstance(value, str)
                       and not any(ord(c) < 32 or ord(c) == 127 for c in value),
                       "PROOF_IDENTIFIER_INVALID")
        name = proof.identifier(schema) + "." + proof.identifier(table)
        limit = proof.MAX_STREAM_ROWS
        proof.need(type(limit) is int and 0 < limit <= 5000000, "TABLE_PROOF_BUDGET_INVALID")
        token = uuid.uuid4().hex
        state = {"token": token, "count": 0, "digest": hashlib.md5(), "limit": limit}
        sql = ("SET LOCAL work_mem='4MB';SET LOCAL temp_file_limit='512MB';"
               "SET LOCAL max_parallel_workers_per_gather=0;SET LOCAL statement_timeout='45s';"
               "SELECT h FROM (SELECT md5(to_jsonb(t)::text) h FROM " + name
               + " t LIMIT " + str(limit + 1) + ") hashes ORDER BY h;"
               "SELECT json_build_object('bos_table_end','" + token + "','count',"
               "(SELECT count(*) FROM (SELECT 1 FROM " + name + " LIMIT "
               + str(limit + 1) + ") counted));")
        self.stream = state
        try:
            return self._request(sql)
        finally:
            self.stream = None

    def close(self, *, check=True):
        if self.closed:
            return
        self.closed = True
        if self.process is None:
            return
        if self.process.poll() is None:
            try:
                self.process.stdin.write(b"ROLLBACK;\n\\q\n")
                self.process.stdin.flush()
                self.process.stdin.close()
                self.process.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                if self.process.poll() is None:
                    if os.name == "posix":
                        try:
                            os.killpg(self.process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    else:
                        self.process.kill()
                    self.process.wait(timeout=5)
        for thread in getattr(self, "readers", []):
            thread.join(timeout=1)
            if thread.is_alive():
                self.bad.set()
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream and not stream.closed:
                try:
                    stream.close()
                except OSError:
                    # The child has been reaped. An already-broken pipe must not
                    # replace the redacted database/timeout failure with raw IO.
                    pass
        if check:
            proof.need(self.process.returncode == 0 and not self.bad.is_set()
                       and not self.errors, "SNAPSHOT_SESSION_FAILED")

    def __exit__(self, *exc):
        self.close(check=not exc or exc[0] is None)
