"""Reproduce the code-only zipapp using Python's standard library."""
from pathlib import Path
import hashlib
import zipfile

FILES = (
    "__main__.py", "backup.py", "capture_cli.py", "capture_guard.py", "container_config.py",
    "discovery.py", "image_archive.py", "proof.py", "snapshot.py", "storage_xattrs.py",
)


def build():
    root = Path(__file__).resolve().parent
    with zipfile.ZipFile(root / "bos.pyz", "w", compression=zipfile.ZIP_STORED) as archive:
        for name in sorted(FILES):
            source = root / name
            if source.is_symlink() or not source.is_file():
                raise ValueError("Invalid source")
            data = source.read_bytes()
            if b"\r" in data:
                raise ValueError("Source must use LF")
            compile(data, name, "exec")
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    digest = hashlib.sha256((root / "bos.pyz").read_bytes()).hexdigest()
    (root / "bos.pyz.sha256").write_text(digest + "  bos.pyz\n", encoding="ascii", newline="\n")
    print(digest)


if __name__ == "__main__":
    build()
