"""Verify vault read-only enforcement as a non-root user.

``test_vault_copy_is_read_only`` cannot fail meaningfully when the suite runs as root (root
bypasses file permissions). This test drops privileges in a forked child and checks that the
operating system really refuses writes to a vault copy while still allowing reads, so the
security guarantee is exercised even in root-only environments such as CI containers.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from iftyedits.storage.originals import OriginalsVault

NOBODY = 65534
OK, WRITE_ALLOWED, READ_FAILED, UNEXPECTED = 0, 10, 11, 12


@pytest.mark.skipif(os.geteuid() != 0, reason="only needed when root would bypass permissions")
def test_vault_copy_refuses_writes_for_unprivileged_user() -> None:
    root = Path(tempfile.mkdtemp(prefix="iftyedits-vault-"))
    try:
        root.chmod(0o755)
        source = root / "source.mp4"
        source.write_bytes(b"original media bytes")
        vault_dir = root / "vault"
        vault_dir.mkdir(mode=0o755)
        imported = OriginalsVault(vault_dir).import_file(source)
        for directory in [vault_dir, *imported.path.parents]:
            if directory.is_relative_to(vault_dir):
                directory.chmod(0o755)
        before = imported.path.read_bytes()

        pid = os.fork()
        if pid == 0:  # child: drop privileges, then try to modify the vault copy
            code = UNEXPECTED
            try:
                os.setgid(NOBODY)
                os.setuid(NOBODY)
                try:
                    with imported.path.open("rb") as handle:
                        handle.read(1)
                except OSError:
                    code = READ_FAILED
                else:
                    try:
                        with imported.path.open("ab") as handle:
                            handle.write(b"tamper")
                        code = WRITE_ALLOWED
                    except PermissionError:
                        code = OK
            finally:
                os._exit(code)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == OK
        assert imported.path.read_bytes() == before
    finally:
        shutil.rmtree(root, ignore_errors=True)
