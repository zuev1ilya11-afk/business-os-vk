"""Read a narrow set of container configs through a live, bound Linux process.

No signals, namespace entry, Docker mutations, writes, or storage-driver paths.
File contents are returned only for the private hashed backup payload.
"""
import base64
import copy
import hashlib
import json
import os
import platform
import re
import select
import socket
import stat
import struct

import backup

ALLOWED_PATHS = frozenset("/etc/postgresql/" + name for name in (
    "pg_hba.conf", "pg_ident.conf", "logging.conf", "postgresql.conf"))
MAX_BYTES = 1048576
FEATURE = "container_config_fd_v1"
DOCKER_SOCKET = "/var/run/docker.sock"


def need(condition, reason):
    if not condition:
        raise backup.Stop(reason)


def _integer(value, high):
    return type(value) is int and 0 <= value <= high


def validate(record, container=None):
    code = "CONTAINER_CONFIG_RECORD_INVALID"
    need(isinstance(record, dict) and set(record) ==
         {"version", "container_id", "image_id", "files"}
         and type(record["version"]) is int and record["version"] == 1, code)
    need(isinstance(record["container_id"], str)
         and re.fullmatch(r"[a-f0-9]{64}", record["container_id"])
         and isinstance(record["image_id"], str)
         and re.fullmatch(r"sha256:[a-f0-9]{64}", record["image_id"]), code)
    if container is not None:
        need(isinstance(container, dict) and container.get("Id") == record["container_id"]
             and container.get("Image") == record["image_id"]
             and isinstance(container.get("Name"), str) and container["Name"].endswith("-db"),
             "CONTAINER_CONFIG_BINDING_CHANGED")
    files = record["files"]
    need(isinstance(files, list) and 1 <= len(files) <= 4, code)
    seen = set()
    for item in files:
        need(isinstance(item, dict) and set(item) ==
             {"path", "bytes", "sha256", "uid", "gid", "mode", "mtime_ns", "content_b64"}, code)
        path = item["path"]
        need(isinstance(path, str) and path in ALLOWED_PATHS and path not in seen, code)
        seen.add(path)
        need(_integer(item["bytes"], MAX_BYTES)
             and _integer(item["uid"], 2**32-1) and _integer(item["gid"], 2**32-1)
             and _integer(item["mode"], 0o777) and _integer(item["mtime_ns"], 2**63-1)
             and isinstance(item["sha256"], str)
             and re.fullmatch(r"[a-f0-9]{64}", item["sha256"])
             and isinstance(item["content_b64"], str)
             and len(item["content_b64"]) <= 4 * ((MAX_BYTES + 2) // 3), code)
        try:
            data = base64.b64decode(item["content_b64"], validate=True)
        except (ValueError, UnicodeError):
            raise backup.Stop(code) from None
        need(base64.b64encode(data).decode("ascii") == item["content_b64"]
             and len(data) == item["bytes"]
             and hashlib.sha256(data).hexdigest() == item["sha256"], code)
    need([item["path"] for item in files] == sorted(seen), code)
    return len(files)


def _signature(s):
    return (s.st_dev, s.st_ino, s.st_nlink, s.st_mode, s.st_uid, s.st_gid,
            s.st_size, s.st_mtime_ns, s.st_ctime_ns)


def _identity(s):
    return s.st_dev, s.st_ino


def _proc_text(path):
    with open(path, "rb") as stream:
        data = stream.read(65537)
    need(len(data) <= 65536, "CONTAINER_CONFIG_PROC_METADATA_INVALID")
    return data.decode("ascii")


def _fdinfo(fd):
    result = {}
    for line in _proc_text("/proc/self/fdinfo/" + str(fd)).splitlines():
        name, separator, value = line.partition(":")
        if separator and name in ("Pid", "NSpid", "mnt_id"):
            need(name not in result, "CONTAINER_CONFIG_PROC_METADATA_INVALID")
            result[name] = value.strip()
    return result


def _mount_id(fd):
    value = _fdinfo(fd).get("mnt_id", "")
    need(re.fullmatch(r"[1-9][0-9]*", value), "CONTAINER_CONFIG_MOUNT_ID_UNAVAILABLE")
    return int(value)


def _view(fd):
    return (*_identity(os.fstat(fd)), _mount_id(fd))


def _same_pid_view(fd, pid):
    fields = _fdinfo(fd)
    need(fields.get("Pid") == str(pid) and fields.get("NSpid", "").split() == [str(pid)],
         "CONTAINER_CONFIG_DOCKER_PID_VIEW_UNPROVEN")
    need(not select.select([fd], [], [], 0)[0], "CONTAINER_CONFIG_DOCKER_PID_VIEW_UNPROVEN")


def _peer_pid_view():
    """Bind the caller's procfs/PID view to the trusted local socket peer.

    pidfd fdinfo exposes namespace vectors without ptrace or extra capabilities.
    A peer outside the caller's PID namespace has credential PID zero; a
    descendant peer or mismatched procfs instance fails the single-vector test.
    """
    self_fd = peer_fd = None
    try:
        self_fd = os.pidfd_open(os.getpid(), 0)
        _same_pid_view(self_fd, os.getpid())
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(5)
            channel.connect(DOCKER_SOCKET)
            peer_pid, peer_uid, _ = struct.unpack(
                "3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            need(peer_pid > 0 and peer_uid == 0,
                 "CONTAINER_CONFIG_DOCKER_PID_VIEW_UNPROVEN")
            option = getattr(socket, "SO_PEERPIDFD", None)
            if option is None:
                # Linux asm-generic UAPI; do not guess another architecture's ABI.
                need(platform.machine() in ("x86_64", "aarch64"),
                     "CONTAINER_CONFIG_SOCKET_PIDFD_UNSUPPORTED")
                option = 77
            try:
                # Obtain the descriptor from the connected socket itself. A
                # numeric pidfd_open(peer_pid) would permit PID reuse here.
                raw_fd = channel.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("i"))
            except OSError:
                raise backup.Stop("CONTAINER_CONFIG_SOCKET_PIDFD_UNSUPPORTED") from None
            need(isinstance(raw_fd, bytes) and len(raw_fd) == struct.calcsize("i"),
                 "CONTAINER_CONFIG_SOCKET_PIDFD_UNSUPPORTED")
            number = struct.unpack("i", raw_fd)[0]
            need(number >= 0, "CONTAINER_CONFIG_SOCKET_PIDFD_UNSUPPORTED")
            peer_fd = number
            os.set_inheritable(peer_fd, False)
            _same_pid_view(peer_fd, peer_pid)
            _same_pid_view(self_fd, os.getpid())
    except backup.Stop:
        raise
    except Exception:
        raise backup.Stop("CONTAINER_CONFIG_DOCKER_PID_VIEW_UNPROVEN") from None
    finally:
        if peer_fd is not None:
            os.close(peer_fd)
        if self_fd is not None:
            os.close(self_fd)


def _cgroup_text(pid):
    return _proc_text("/proc/" + str(pid) + "/cgroup")


def _check_cgroup(pid, container_id):
    wanted = {container_id, "docker-" + container_id + ".scope"}
    matches = False
    for line in _cgroup_text(pid).splitlines():
        parts = line.split(":", 2)
        need(len(parts) == 3 and parts[0].isdigit() and parts[2].startswith("/"),
             "CONTAINER_CONFIG_CGROUP_UNAVAILABLE")
        matches = matches or bool(wanted.intersection(parts[2].split("/")))
    need(matches, "CONTAINER_CONFIG_CGROUP_MISMATCH")


def _binding(container):
    code = "CONTAINER_CONFIG_PROCESS_INVALID"
    need(isinstance(container, dict), code)
    state = container.get("State")
    need(isinstance(state, dict) and state.get("Running") is True
         and state.get("Status") == "running" and not state.get("Paused")
         and not state.get("Restarting") and type(state.get("Pid")) is int
         and 1 < state["Pid"] < 2**31 and state["Pid"] != os.getpid()
         and isinstance(state.get("StartedAt"), str) and state["StartedAt"], code)
    need(isinstance(container.get("Id"), str)
         and re.fullmatch(r"[a-f0-9]{64}", container["Id"])
         and isinstance(container.get("Image"), str)
         and re.fullmatch(r"sha256:[a-f0-9]{64}", container["Image"])
         and isinstance(container.get("Name"), str) and container["Name"].endswith("-db")
         and isinstance(container.get("Config"), dict)
         and isinstance(container.get("HostConfig"), dict)
         and isinstance(container.get("Mounts"), list)
         and _integer(container.get("RestartCount"), 2**31-1), code)
    need("PidMode" in container["HostConfig"]
         and container["HostConfig"]["PidMode"] in ("", "private"),
         "CONTAINER_CONFIG_PID_MODE_UNSUPPORTED")
    return copy.deepcopy({key: container[key] for key in
        ("Id", "Image", "Name", "Config", "HostConfig", "Mounts", "RestartCount")}) | {
            "pid": state["Pid"], "started_at": state["StartedAt"]}


class Lease:
    def __init__(self, container, paths, runner):
        need(isinstance(paths, (list, tuple)) and 1 <= len(paths) <= 4
             and all(isinstance(p, str) and p in ALLOWED_PATHS for p in paths)
             and len(set(paths)) == len(paths), "CONTAINER_CONFIG_PATH_UNSUPPORTED")
        self.container = copy.deepcopy(container)
        self.binding = _binding(container)
        self.paths = sorted(paths)
        self.runner = runner
        self.pid = self.binding["pid"]
        self.pidfd = self.rootfd = self.nsfd = None
        self.closed = False
        self.record = self.signatures = None

    def _inspect(self):
        raw = self.runner(["container", "inspect", self.binding["Id"]],
                          timeout=30, limit=16 * backup.MIB)
        need(isinstance(raw, bytes) and len(raw) <= 16 * backup.MIB,
             "CONTAINER_CONFIG_INSPECT_FAILED")
        try:
            values = json.loads(raw)
        except (ValueError, UnicodeError):
            raise backup.Stop("CONTAINER_CONFIG_INSPECT_FAILED") from None
        need(isinstance(values, list) and len(values) == 1
             and _binding(values[0]) == self.binding, "CONTAINER_CONFIG_BINDING_CHANGED")

    def _alive(self):
        need(self.pidfd is not None and not select.select([self.pidfd], [], [], 0)[0],
             "CONTAINER_CONFIG_PROCESS_EXITED")

    def _check(self):
        need(not self.closed and self.rootfd is not None,
             "CONTAINER_CONFIG_LEASE_CLOSED")
        self._alive()
        _peer_pid_view()
        self._inspect()
        self._alive()
        need(_fdinfo(self.pidfd).get("Pid") == str(self.pid),
             "CONTAINER_CONFIG_DOCKER_PID_VIEW_UNPROVEN")
        _check_cgroup(self.pid, self.binding["Id"])
        root = "/proc/" + str(self.pid)
        need(_identity(os.stat(root + "/ns/mnt")) == _identity(os.fstat(self.nsfd)),
             "CONTAINER_CONFIG_NAMESPACE_CHANGED")
        fresh_root = os.open(root + "/root", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            need(_view(fresh_root) == _view(self.rootfd), "CONTAINER_CONFIG_ROOT_CHANGED")
        finally:
            os.close(fresh_root)
        need(_identity(os.stat(root + "/ns/mnt")) == _identity(os.fstat(self.nsfd)),
             "CONTAINER_CONFIG_NAMESPACE_CHANGED")
        need(_identity(os.stat(root + "/ns/user")) ==
             _identity(os.stat("/proc/self/ns/user")), "CONTAINER_CONFIG_USERNS_UNSUPPORTED")
        self._alive()

    def _file(self, path):
        directory = os.dup(self.rootfd)
        file_fd = path_fd = None
        try:
            parts = path.split("/")[1:]
            for name in parts[:-1]:
                next_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                  | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory)
                os.close(directory)
                directory = next_fd
            # O_PATH classifies the pinned inode without invoking device/FIFO IO.
            path_fd = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                              dir_fd=directory)
            before = os.fstat(path_fd)
            need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
                 and not before.st_mode & 0o7000 and 0 <= before.st_size <= MAX_BYTES,
                 "CONTAINER_CONFIG_FILE_UNSAFE")
            # This is our own held FD, not a source-controlled pathname. The
            # inode cannot change type after validation or be swapped by rename.
            file_fd = os.open("/proc/self/fd/" + str(path_fd),
                              os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            need(_signature(before) == _signature(os.fstat(file_fd)),
                 "CONTAINER_CONFIG_FILE_CHANGED")
            need(not os.listxattr(file_fd), "CONTAINER_CONFIG_XATTRS_REQUIRE_REVIEW")
            chunks, length = [], 0
            while True:
                data = os.read(file_fd, min(65536, MAX_BYTES + 1 - length))
                if not data:
                    break
                chunks.append(data)
                length += len(data)
                need(length <= MAX_BYTES, "CONTAINER_CONFIG_FILE_LIMIT")
            need(not os.listxattr(file_fd), "CONTAINER_CONFIG_XATTRS_REQUIRE_REVIEW")
            need(_signature(before) == _signature(os.fstat(file_fd)) and length == before.st_size,
                 "CONTAINER_CONFIG_FILE_CHANGED")
            raw = b"".join(chunks)
            return {"path": path, "bytes": length, "sha256": hashlib.sha256(raw).hexdigest(),
                    "uid": before.st_uid, "gid": before.st_gid,
                    "mode": stat.S_IMODE(before.st_mode), "mtime_ns": before.st_mtime_ns,
                    "content_b64": base64.b64encode(raw).decode("ascii")}, _signature(before)
        finally:
            if file_fd is not None:
                os.close(file_fd)
            if path_fd is not None:
                os.close(path_fd)
            os.close(directory)

    def _read(self):
        self._check()
        files, signatures = [], {}
        for path in self.paths:
            item, identity = self._file(path)
            files.append(item)
            signatures[path] = identity
        self._check()
        record = {"version": 1, "container_id": self.binding["Id"],
                  "image_id": self.binding["Image"], "files": files}
        validate(record, self.container)
        return record, signatures

    def __enter__(self):
        try:
            need(os.name == "posix" and hasattr(os, "pidfd_open")
                 and hasattr(os, "O_PATH") and hasattr(os, "listxattr")
                 and os.geteuid() == 0, "CONTAINER_CONFIG_NATIVE_LINUX_REQUIRED")
            _peer_pid_view()
            self._inspect()
            self.pidfd = os.pidfd_open(self.pid, 0)
            self._alive()
            root = "/proc/" + str(self.pid)
            self.nsfd = os.open(root + "/ns/mnt", os.O_RDONLY | os.O_CLOEXEC)
            self.rootfd = os.open(root + "/root", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
            need(_identity(os.stat(root + "/ns/mnt")) == _identity(os.fstat(self.nsfd)),
                 "CONTAINER_CONFIG_NAMESPACE_CHANGED")
            need(_identity(os.fstat(self.rootfd)) != _identity(os.stat("/")),
                 "CONTAINER_CONFIG_HOST_ROOT_REFUSED")
            self.record, self.signatures = self._read()
            return self
        except BaseException as exc:
            self.close()
            if isinstance(exc, (backup.Stop, KeyboardInterrupt, SystemExit)):
                raise
            raise backup.Stop("CONTAINER_CONFIG_PROCESS_VIEW_UNAVAILABLE") from None

    def verify(self):
        try:
            current, signatures = self._read()
            need(current == self.record and signatures == self.signatures,
                 "CONTAINER_CONFIG_SOURCE_CHANGED")
            return copy.deepcopy(self.record)
        except backup.Stop:
            raise
        except Exception:
            raise backup.Stop("CONTAINER_CONFIG_RECHECK_FAILED") from None

    def close(self):
        self.closed = True
        for name in ("nsfd", "rootfd", "pidfd"):
            fd = getattr(self, name)
            if fd is not None:
                setattr(self, name, None)
                os.close(fd)

    def __exit__(self, *exc):
        self.close()
