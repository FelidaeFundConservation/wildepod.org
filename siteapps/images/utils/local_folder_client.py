# Copyright (c) 2026 Felidae Conservation Fund info@felidaefund.org
#
# This source code is licensed under the MIT license found in the
# LICENSE file in the root directory of this source tree.

"""A stand-in for the Dropbox client that reads and writes a folder on this computer.

Used when UPLOAD_SOURCE is "local_folder" (config.settings.local only), so uploads can be tried
without Dropbox credentials: copy a camera card's images into the folder an upload names, mark the
upload complete, and the normal pipeline imports them.

It implements only the Dropbox calls the upload pipeline makes, and returns the Dropbox SDK's own
metadata and error types, so images.processors.upload runs unchanged against it. Paths are
Dropbox-style: "/folder/file.jpg", relative to the root folder, matched without regard to case.
"""

import hashlib
import mimetypes
import os
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from dropbox import exceptions, files
from PIL import Image as PILImage
from PIL import UnidentifiedImageError

# Dropbox's content hash works on 4 MiB blocks.
CONTENT_HASH_BLOCK_SIZE = 4 * 1024 * 1024

EXIF_IFD = 0x8769
GPS_IFD = 0x8825
EXIF_DATETIME_ORIGINAL = 36867
EXIF_DATETIME = 306

# The only thumbnail size the pipeline asks for.
THUMBNAIL_SIZES = {"w1024h768": (1024, 768)}


def dropbox_content_hash(path):
    """The same hash Dropbox reports as content_hash, so images are keyed exactly as in the cloud."""
    block_hashes = b""
    with open(path, "rb") as f:
        while block := f.read(CONTENT_HASH_BLOCK_SIZE):
            block_hashes += hashlib.sha256(block).digest()
    return hashlib.sha256(block_hashes).hexdigest()


class LocalFolderClient:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # Paths
    # --------------------------------------------------------------------------------------------

    def local_path(self, dropbox_path):
        """The real path for a Dropbox-style path. Components that do not exist are kept as given."""
        current = self.root
        for part in [p for p in str(dropbox_path).split("/") if p]:
            if part in (".", ".."):
                raise ValueError(f"Path {dropbox_path!r} must not contain '.' or '..'")
            candidate = current / part
            if current.is_dir():
                # Dropbox paths are case-insensitive, and the pipeline passes path_lower around.
                # Take the name as stored, even where the disk ignores case (macOS), so path_display
                # keeps the original casing as Dropbox's does.
                names = [child.name for child in current.iterdir()]
                if part not in names:
                    matches = [name for name in names if name.lower() == part.lower()]
                    if matches:
                        candidate = current / matches[0]
            current = candidate
        return current

    def _dropbox_path(self, local_path):
        return "/" + local_path.relative_to(self.root).as_posix()

    def _file_metadata(self, local_path, media_info=None):
        stat = local_path.stat()
        modified = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).replace(tzinfo=None, microsecond=0)
        display = self._dropbox_path(local_path)
        return files.FileMetadata(
            name=local_path.name,
            id="id:" + hashlib.sha1(display.lower().encode()).hexdigest()[:22],
            client_modified=modified,
            server_modified=modified,
            rev=format(stat.st_mtime_ns, "x").rjust(9, "0"),
            size=stat.st_size,
            path_lower=display.lower(),
            path_display=display,
            content_hash=dropbox_content_hash(local_path),
            media_info=media_info,
        )

    def _thumbnail_error(self, error, dropbox_path):
        """What Dropbox raises when it can't make a thumbnail of a file."""
        return exceptions.ApiError("local", error, f"Can't make a thumbnail of {dropbox_path}", None)

    def _not_found(self, dropbox_path):
        error = files.GetMetadataError.path(files.LookupError.not_found)
        return exceptions.ApiError("local", error, f"{dropbox_path} not found in {self.root}", None)

    # Folders and file requests
    # --------------------------------------------------------------------------------------------

    def files_create_folder(self, path):
        folder = self.local_path(path)
        if folder.exists():
            error = files.CreateFolderError.path(files.WriteError.conflict(files.WriteConflictError.folder))
            raise exceptions.ApiError("local", error, f"{path} already exists", None)
        folder.mkdir(parents=True)
        return files.FolderMetadata(
            name=folder.name, path_lower=path.lower(), path_display=path, id=f"id:{uuid.uuid4().hex[:22]}"
        )

    def file_requests_create(self, title, destination):
        """There is no upload page locally: the "request" points at the folder to copy images into."""
        folder = self.local_path(destination)
        folder.mkdir(parents=True, exist_ok=True)
        return SimpleNamespace(id=f"local-{uuid.uuid4().hex}", url=folder.as_uri(), is_open=True)

    def file_requests_update(self, id, open=None):
        return SimpleNamespace(id=id, is_open=open)

    def files_upload(self, f, path, mode=None):
        target = self.local_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f)
        return self._file_metadata(target)

    # Listing and metadata
    # --------------------------------------------------------------------------------------------

    def files_list_folder(self, path, recursive=False):
        folder = self.local_path(path)
        if not folder.is_dir():
            raise self._not_found(path)

        entries = []
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            here = Path(dirpath)
            for name in dirnames:
                sub = here / name
                display = self._dropbox_path(sub)
                entries.append(
                    files.FolderMetadata(
                        name=name, path_lower=display.lower(), path_display=display, id=f"id:{uuid.uuid4().hex[:22]}"
                    )
                )
            for name in sorted(filenames):
                entries.append(self._file_metadata(here / name))
            if not recursive:
                break

        return SimpleNamespace(entries=entries, has_more=False, cursor=None)

    def files_list_folder_continue(self, cursor):
        return SimpleNamespace(entries=[], has_more=False, cursor=None)

    def files_get_metadata(self, path, include_media_info=False):
        local_path = self.local_path(path)
        if not local_path.is_file():
            raise self._not_found(path)
        media_info = self._media_info(local_path) if include_media_info else None
        return self._file_metadata(local_path, media_info=media_info)

    def _media_info(self, local_path):
        """Photo or video metadata as Dropbox gives it; None for any other file, as Dropbox does."""
        mime, _ = mimetypes.guess_type(local_path.name)
        if mime and mime.startswith("video/"):
            return files.MediaInfo.metadata(files.VideoMetadata())

        try:
            with PILImage.open(local_path) as img:
                width, height = img.size
                exif = img.getexif()
        except (UnidentifiedImageError, OSError):
            return None

        return files.MediaInfo.metadata(
            files.PhotoMetadata(
                dimensions=files.Dimensions(height=height, width=width),
                time_taken=_exif_time_taken(exif),
                location=_exif_location(exif),
            )
        )

    # Thumbnails
    # --------------------------------------------------------------------------------------------

    def files_get_thumbnail_v2(self, resource, format=None, size=None, mode=None):
        path = resource.get_path()
        local_path = self.local_path(path)
        if not local_path.is_file():
            raise self._not_found(path)

        box = THUMBNAIL_SIZES.get(size._tag if size is not None else "w1024h768", (1024, 768))
        try:
            with PILImage.open(local_path) as img:
                img = img.convert("RGB")
                # "bestfit": shrink to fit inside the box, keeping the aspect ratio, never enlarging.
                img.thumbnail(box)
                out = BytesIO()
                img.save(out, format="JPEG", quality=85)
        except UnidentifiedImageError as exc:
            raise self._thumbnail_error(files.ThumbnailV2Error.unsupported_image, path) from exc
        except OSError as exc:  # e.g. a truncated photo, which opens but fails to load
            raise self._thumbnail_error(files.ThumbnailV2Error.conversion_error, path) from exc

        return self._file_metadata(local_path), SimpleNamespace(content=out.getvalue())


def _exif_time_taken(exif):
    raw = exif.get_ifd(EXIF_IFD).get(EXIF_DATETIME_ORIGINAL) or exif.get(EXIF_DATETIME)
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def _exif_location(exif):
    gps = exif.get_ifd(GPS_IFD)
    # GPSLatitudeRef 1, GPSLatitude 2, GPSLongitudeRef 3, GPSLongitude 4
    if not all(key in gps for key in (1, 2, 3, 4)):
        return None
    try:
        latitude = _degrees(gps[2]) * (-1 if gps[1] == "S" else 1)
        longitude = _degrees(gps[4]) * (-1 if gps[3] == "W" else 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return files.GpsCoordinates(latitude=latitude, longitude=longitude)


def _degrees(dms):
    d, m, s = (float(v) for v in dms)
    return d + m / 60 + s / 3600
