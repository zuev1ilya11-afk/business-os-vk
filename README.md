# Business OS — private capture utility

This branch is a **code-only delivery channel**, not an application release.
Its entry point supports only `capture` and `verify`. It cannot deploy an
application, migrate a database, activate discipline controls, or restore data.
Do not merge this delivery branch into an application branch.

## Requirements and safety boundaries

- Native Linux, Python 3.10+, root, local Docker Unix socket.
- A previously inspected, supported six-container Business OS deployment.
  Supply the release directory and database name privately on the server.
  The container prefix is derived from the `release-<id>` directory basename.
- The tool pins the reviewed frontend build/version-file digest and verifies
  service routing, mounted paths, configured images and database identity.
  A different layout is refused, not automatically adapted.
- It reads the live database using an exported read-only snapshot and saves a
  logical dump, roles, mounted files/configuration and the selected cached images.
  It does not restart services, install dependencies, create Docker resources,
  perform business writes, or upload artifacts.
- Files must remain stable across capture. Unsupported xattrs/ACLs, symlinks,
  hardlinks, special files, ambiguous layouts and unsupported table sizes cause
  refusal. This is intentionally conservative; do not bypass the checks.
- The two reviewed Linux Storage attributes `user.supabase.cache-control` and
  `user.supabase.content-type` are preserved, not ignored. They are accepted
  only on regular single-link files beneath the exact file-backend Storage
  source derived from the inspected container mounts. Other attributes, ACLs,
  directories, special files and out-of-scope targets still cause refusal.
  Values remain opaque bytes (including empty values), bounded to 64 KiB each
  and 16 MiB total. No source attributes are written or removed.
- Attribute bytes and digests remain private in `private-config.json`; a
  separate per-file/key hash binding in `inventory.json` proves coverage.
  Reads use no-follow descriptor traversal and inode/stat/name-set checks.
  Initial and final scans must agree before a bundle can be promoted.
  Empty attribute sets are also read through pinned descriptors and checked
  for concurrent changes. File-content hashing and archiving classify the
  inode before opening it for I/O, including refusal of a substituted FIFO.
  Keep the capture receipt's manifest digest separately: internal hashes
  alone do not authenticate a bundle against rewriting of every payload/hash.
- Storage-attribute preservation was introduced in **bundle format 3** with
  `storage_xattrs_v1`, plus `container_config_fd_v1` when applicable. Format
  1/2 readers refuse these bundles. Never strip metadata/feature markers or
  downgrade the format to make an old restorer accept one.
  A format3-capable production restore/rollback is **not provided** here.
  Synthetic Linux tests reconstruct new fixture files and compare exact bytes
  and metadata; that is not a production restore drill or recovery readiness.
- Four known PostgreSQL configuration paths under `/etc/postgresql` may be
  inside the running database container rather than a host mount. For these,
  the native Linux reader binds the exact Docker process with a pidfd and
  read-only `/proc/PID/root` descriptors. It rejects a dead/replaced process,
  a different user namespace, the host root, changed mount namespace, links,
  special files, xattrs and files over 1 MiB. It neither enters namespaces nor
  signals processes. No storage-driver directory or GraphDriver field is used.
  The local Docker socket peer and caller must have a proven common PID view;
  the target process must match the exact Docker cgroup scope. Root mount IDs
  are compared as well as inode/device identity. Leaves are classified through
  `O_PATH` before any I/O-capable open.
  This path requires kernel support for socket-bound peer pidfds
  (`SO_PEERPIDFD`, Linux 6.5+), a private source PID namespace, and sufficient
  native-host permissions. Unsupported kernels or process views stop capture;
  there is no numeric-PID fallback or automatic privilege change.
- Such files are preserved as bounded bytes plus UID/GID, mode, modification
  time and SHA-256 inside the **private** hashed proof. A successful receipt
  includes `container_config_files` and `bundle_format`.
  The private selected-path list must exactly match the stored file proof.
- Container-local configuration preservation was introduced in **bundle format 2**, requiring
  `container_config_fd_v1`. Older restore tools deliberately refuse it.
  Do not lower the format number or remove its feature marker to force an old
  restorer to run: it would omit configuration. A format2-capable isolated
  restore must still be implemented and verified before deployment. Current native
  streamed captures use format 4 while retaining these required feature markers.
- Fingerprints cover supported application tables, roles and Storage object
  references. They are private evidence for a later isolated restore, not proof
  that application behavior or disaster recovery has already been tested.
- Output is restricted to `/root/bos-protection`. Bundles contain credentials
  and real data. They are private local files, **not encrypted or offsite copies**.
  Never commit, upload publicly, or paste their contents into an issue.
- A same-disk copy does not protect against disk loss. A separate verified
  private copy and a successful isolated restore are required before deployment.

## Large-table proofs

Native capture streams sorted row digests through the same owned read-only,
repeatable-read session that exports the database dump snapshot. The client
updates the digest incrementally, instead of collecting the row hashes in a
large aggregate. Duplicates and SQL NULL hashes retain the previous count/hash
semantics. A per-table end token and an independent count in that snapshot
must match; incomplete, invalid or excessive output stops capture.

The hard table budget is 5,000,000 rows, with at most one extra row inspected
to detect overflow. A prefix is never accepted as a complete table. Storage
reference limits and table selection are unchanged; no history is excluded.
Every proven database data/tablespace source requires at least 1 GiB free.
The session uses transaction-local work_mem 4 MiB, temp_file_limit 512 MiB,
parallel gather disabled and a 45-second statement timeout. The client query
deadline and owned-process cleanup still apply. No global setting, role grant,
cron configuration or service restart is performed.

These captures require **bundle format 4**, proof method
`sorted_md5_stream_v1`, and required feature `table_fingerprint_stream_v1`,
plus the applicable container-config and Storage-xattr features. Readers for
formats 1/2/3 must refuse format 4, not ignore the method marker. Restore proof
comparison must use the matching streamed method.

Synthetic native PostgreSQL tests include a 1.7-million-row capture and restore,
and a concurrent source insert outside the captured snapshot. This is component
evidence, not a production restore/rollback drill. A complete format4 production
restorer and a verified independent copy remain required before deployment.

## Usage

Download from an immutable commit, compare the SHA-256 with the separately
retained release receipt, then run:

```sh
python3 -I bos.pyz --help
python3 -I bos.pyz capture "$RELEASE" "$DATABASE"
python3 -I bos.pyz verify "$CAPTURE_ID"
```

Set `RELEASE` and `DATABASE` privately from the inspected deployment; they are
not shipped in this repository. Do not pipe downloaded code into a shell.
On failure, stop and retain the partial bundle for private diagnosis. Do not
delete existing backups or rerun blindly. A success receipt explicitly reports
`restore: NOT_RUN`, `independent_copy: NOT_VERIFIED`,
`production_deployment: false`, and `disaster_recovery_ready: false`.

The public entry point is `bos.pyz`; other modules are implementation details.
Only fixed error codes and aggregate evidence are emitted. Keep receipts
private too. No customer data, server configuration, backups, logs, test
fixtures, application history or workflow definitions are included here.

## Reproducible package

Run `python3 build.py` from a checked-out immutable revision. The explicit
ten-file allowlist, fixed ZIP metadata and uncompressed bytes make
`bos.pyz` reproducible. `bos.pyz.sha256` records its digest, but a digest
downloaded alongside an artifact is not independent authentication: compare
against the separately retained receipt.

Local validation includes actual PostgreSQL 17 synthetic snapshot/dump/restore
tests, file/reference checks and negative cases. These tests are not a
production restore drill or an application acceptance test.
