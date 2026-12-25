#!/usr/bin/env python3
"""Usage: scripts/build_release.py <tag> <outdir>

Writes what a release of dev consists of to <outdir>, and publishes nothing:
dev-cli.tar.gz, everything in src/ with herdr-core.json, LICENSE and the file
version, which holds the tag; dev-install by itself; and SHA256SUMS of both. It takes
the files as they are in this checkout, and the same files always give the
same bytes: no times, owners or modes of the checkout get in.
"""

import gzip
import hashlib
import io
import re
import sys
import tarfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main(tag, outdir):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", tag):
        sys.exit(f"{tag!r} cannot name a release: letters, digits, . _ + -, not starting with a sign")
    src = REPO / "src"
    files = {path.relative_to(src).as_posix(): path for path in src.rglob("*")
             if path.is_file() and not any(part.startswith((".", "__pycache__")) for part in path.relative_to(src).parts)}
    content = {name: (path.read_bytes(), 0o755 if path.stat().st_mode & 0o100 else 0o644)
               for name, path in files.items()}
    for name in ("herdr-core.json", "LICENSE"):
        content[name] = (REPO / name).read_bytes(), 0o644
    content["version"] = f"{tag}\n".encode(), 0o644
    packed = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=packed, mode="wb", mtime=0) as zipped, \
            tarfile.open(fileobj=zipped, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, (data, mode) in sorted(content.items()):
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(data), mode
            tar.addfile(entry, io.BytesIO(data))
    release = {"dev-cli.tar.gz": packed.getvalue(), "dev-install": content["dev-install"][0]}
    release["SHA256SUMS"] = "".join(f"{hashlib.sha256(data).hexdigest()}  {name}\n"
                                    for name, data in release.items()).encode()
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    for name, data in release.items():
        (outdir / name).write_bytes(data)
        print(outdir / name)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__.splitlines()[0])
    main(*sys.argv[1:])
