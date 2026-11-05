"""Private originals, addressed only by server-generated UUIDs."""

import hashlib
import os
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from atlas_api.ingestion_errors import IngestionError

MULTIPART_OVERHEAD = 64 * 1024


def storage_lock(db: Session, key: UUID, *, wait: bool = True) -> bool:
    # A UUID-derived advisory lock protects both partial and published filenames.
    number = int.from_bytes(key.bytes[:8], signed=True)
    if wait:
        db.execute(select(func.pg_advisory_xact_lock(number)))
        return True
    return bool(db.scalar(select(func.pg_try_advisory_xact_lock(number))))


def original_path(root: Path, key: UUID) -> Path:
    return root / f"{key.hex}.pdf"


def delete_files(root: Path, key: UUID) -> None:
    original_path(root, key).unlink(missing_ok=True)
    (root / f"{key.hex}.part").unlink(missing_ok=True)


def store_pdf(root: Path, key: UUID, stream: BinaryIO, maximum: int) -> str:
    first = stream.read(8)
    if not first.startswith(b"%PDF-"):
        raise IngestionError("invalid_pdf", "Select a nonempty PDF file.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial = root / f"{key.hex}.part"
    checksum = hashlib.sha256()
    size = 0
    try:
        with partial.open("xb") as target:
            block = first
            while block:
                size += len(block)
                if size > maximum:
                    raise IngestionError("upload_too_large", "The PDF exceeds the upload limit.")
                checksum.update(block)
                target.write(block)
                block = stream.read(65536)
            target.flush()
            os.fsync(target.fileno())
        partial.replace(original_path(root, key))
        if os.name == "posix":
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        partial.unlink(missing_ok=True)
    return checksum.hexdigest()
