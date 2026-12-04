"""Bounded owned psql process holding one read-only exported snapshot."""
import json
import os
import queue
import re
import signal
import subprocess
import threading

import backup
import proof


class Snapshot:
    def __init__(self, command, expected_database, *, timeout=60, limit=32 * backup.MIB,
                 env=None):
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
                row = self.process.stdout.readline(self.limit + 1)
                if not row:
                    self._emit(None)
                    return
                if len(row) > self.limit:
                    self.bad.set()
                    self._emit(None)
                    return
                self._emit(row)
        except (OSError, ValueError):
            self.bad.set()
            self._emit(None)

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
        proof.need(not self.closed and len(sql.encode("utf-8")) <= 16384,
                   "SNAPSHOT_REQUEST_INVALID")
        try:
            self.process.stdin.write((sql.rstrip() + "\n").encode())
            self.process.stdin.flush()
            row = self.rows.get(timeout=self.timeout)
        except queue.Empty:
            raise backup.Stop("SNAPSHOT_QUERY_TIMEOUT") from None
        except (BrokenPipeError, OSError, ValueError):
            raise backup.Stop("SNAPSHOT_PROCESS_FAILED") from None
        if row is None or self.bad.is_set():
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
