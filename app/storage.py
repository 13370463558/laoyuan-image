"""Image storage helpers: safe paths, PNG + WebP thumbnails, file copying and cleanup."""

import io
import os
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from PIL import Image

THUMB_MAX_SIDE = 512
THUMB_QUALITY = 80
UPLOAD_TTL_SECONDS = 24 * 3600
GENERATION_TTL_SECONDS = 24 * 3600

_STORAGE_ROOTS = ("uploads", "images", "thumbs", "creations", "gallery")


@dataclass
class SavedImage:
    file_path: Path
    thumb_path: Path
    width: int
    height: int


def safe_join(base: Path, *parts: str) -> Path:
    """Join ``parts`` onto ``base``, rejecting absolute paths and parent traversal."""
    base_path = Path(base).resolve()
    for part in parts:
        candidate = Path(str(part))
        if candidate.is_absolute():
            raise ValueError("absolute path is not allowed")
        if ".." in candidate.parts:
            raise ValueError("parent traversal is not allowed")
    target = base_path.joinpath(*parts).resolve()
    if target != base_path and base_path not in target.parents:
        raise ValueError("path escapes base directory")
    return target


def _normalize_mode(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        return image.convert("RGBA")
    return image.convert("RGB")


def _decode_image(data: bytes) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:
        raise ValueError("not an image") from None
    return _normalize_mode(image)


def _open_image(path: Path) -> Image.Image:
    try:
        image = Image.open(path)
        image.load()
    except Exception:
        raise ValueError("not an image") from None
    return _normalize_mode(image)


def _save_thumb(image: Image.Image, thumb_path: Path) -> None:
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    thumb = image.copy()
    thumb.thumbnail((THUMB_MAX_SIDE, THUMB_MAX_SIDE), Image.Resampling.LANCZOS)
    thumb.save(thumb_path, format="WEBP", quality=THUMB_QUALITY)


def save_generation_image(
    data_dir: Path,
    user_id: str,
    generation_id: str,
    index: int,
    data: bytes,
    max_upload_mb: int,
) -> SavedImage:
    """Decode ``data``, store the original PNG and a 512px WebP thumbnail."""
    data_dir = Path(data_dir)
    if len(data) > int(max_upload_mb) * 1024 * 1024:
        raise ValueError("image too large")
    image = _decode_image(data)
    width, height = image.size

    file_path = safe_join(data_dir, "images", user_id, generation_id, f"{index}.png")
    file_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(file_path, format="PNG")

    thumb_path = safe_join(data_dir, "thumbs", f"{generation_id}_{index}.webp")
    _save_thumb(image, thumb_path)
    return SavedImage(file_path=file_path, thumb_path=thumb_path, width=width, height=height)


def copy_file(src: Path, dst: Path) -> None:
    """Copy ``src`` to ``dst`` atomically (temp file in the destination directory)."""
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=str(dst.parent), prefix=f".{dst.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out, open(src, "rb") as inp:
            while True:
                chunk = inp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        os.replace(tmp_name, dst)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _copy_with_thumb(src: Path, dst: Path, thumb_path: Path) -> SavedImage:
    image = _open_image(Path(src))
    width, height = image.size
    copy_file(src, dst)
    _save_thumb(image, thumb_path)
    return SavedImage(file_path=dst, thumb_path=thumb_path, width=width, height=height)


def copy_to_creations(data_dir: Path, creation_id: str, src: Path) -> SavedImage:
    """Copy a generation image into the creations store plus its thumbnail."""
    data_dir = Path(data_dir)
    dst = safe_join(data_dir, "creations", f"{creation_id}.png")
    thumb = safe_join(data_dir, "thumbs", f"creation_{creation_id}.webp")
    return _copy_with_thumb(Path(src), dst, thumb)


def copy_to_gallery(data_dir: Path, post_id: str, src: Path) -> SavedImage:
    """Copy an image into the gallery store plus its thumbnail."""
    data_dir = Path(data_dir)
    dst = safe_join(data_dir, "gallery", f"{post_id}.png")
    thumb = safe_join(data_dir, "thumbs", f"gallery_{post_id}.webp")
    return _copy_with_thumb(Path(src), dst, thumb)


def _normalize_reference(value: str) -> str:
    text = str(value).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = text.lstrip("/")
    if text.startswith("data/"):
        text = text[len("data/"):]
    return text


def _reference_keys(data_dir: Path, value: Optional[str]) -> set:
    """Normalize a stored path into keys relative to ``data_dir``."""
    if not value:
        return set()
    keys = set()
    raw = str(value).strip()
    if not raw:
        return keys
    path = Path(raw)
    if path.is_absolute():
        try:
            keys.add(path.resolve().relative_to(data_dir).as_posix())
        except ValueError:
            pass
    else:
        keys.add(_normalize_reference(raw))
        try:
            keys.add((data_dir / path).resolve().relative_to(data_dir).as_posix())
        except ValueError:
            pass
    return {key for key in keys if key and not key.startswith("../")}


def _load_references(db_path: Path, data_dir: Path) -> tuple[dict, bool]:
    """Load stored IDs/paths. Returns ``(references, ok)``; never deletes on ``ok=False``."""
    references: dict = {
        "generation_ids": set(),
        "generation_created": {},
        "saved_generation_ids": set(),
        "creation_ids": set(),
        "creation_paths": set(),
        "gallery_ids": set(),
        "gallery_paths": set(),
    }
    db_path = Path(db_path)
    if not db_path.is_file():
        return references, False
    try:
        uri = "file:" + quote(str(db_path.resolve())) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if not {"generations", "creations", "gallery_posts"} <= tables:
                return references, False
            for generation_id, created_at in conn.execute(
                "SELECT id, created_at FROM generations"
            ):
                references["generation_ids"].add(generation_id)
                references["generation_created"][generation_id] = created_at
            for creation_id, generation_id, file_path, thumb_path in conn.execute(
                "SELECT id, generation_id, file_path, thumb_path FROM creations"
            ):
                references["creation_ids"].add(creation_id)
                if generation_id:
                    references["saved_generation_ids"].add(generation_id)
                references["creation_paths"].update(_reference_keys(data_dir, file_path))
                references["creation_paths"].update(_reference_keys(data_dir, thumb_path))
            for post_id, file_path, thumb_path in conn.execute(
                "SELECT id, file_path, thumb_path FROM gallery_posts"
            ):
                references["gallery_ids"].add(post_id)
                references["gallery_paths"].update(_reference_keys(data_dir, file_path))
                references["gallery_paths"].update(_reference_keys(data_dir, thumb_path))
        finally:
            conn.close()
    except sqlite3.Error:
        return references, False
    return references, True


def _file_key(data_dir: Path, path: Path) -> Optional[str]:
    try:
        return path.resolve().relative_to(data_dir.resolve()).as_posix()
    except ValueError:
        return None


def _delete(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def _remove_empty_dirs(data_dir: Path) -> int:
    removed = 0
    for root_name in _STORAGE_ROOTS:
        root = data_dir / root_name
        if not root.is_dir():
            continue
        for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
            directory = Path(dirpath)
            if directory == root:
                continue
            try:
                if not any(directory.iterdir()):
                    directory.rmdir()
                    removed += 1
            except OSError:
                pass
    return removed


def cleanup_files(db_path: Path, data_dir: Path, now: Optional[int] = None) -> dict:
    """Remove stale uploads, unsaved/unreferenced generation images and orphan files.

    Expired ``creations`` rows/files are handled by the creations cleanup, not here.
    """
    now = int(time.time()) if now is None else int(now)
    data_dir = Path(data_dir).resolve()
    upload_cutoff = now - UPLOAD_TTL_SECONDS
    generation_cutoff = now - GENERATION_TTL_SECONDS
    stats = {"uploads": 0, "generations": 0, "orphans": 0, "thumbs": 0, "dirs": 0, "error": False}
    references, references_ok = _load_references(Path(db_path), data_dir)
    stats["error"] = not references_ok

    # 1. Uploaded reference files older than 24 hours (mtime based, spec:189).
    uploads_root = data_dir / "uploads"
    if uploads_root.is_dir():
        for path in uploads_root.rglob("*"):
            if path.is_file() and int(path.stat().st_mtime) < upload_cutoff:
                if _delete(path):
                    stats["uploads"] += 1

    # Anything below deletes by DB ID/reference. Fail closed: if the DB could not
    # be read, keep every retained file rather than treating it as an orphan.
    if references_ok:
        # 2. Generation images: drop stale unsaved ones and files whose record is gone.
        #    Staleness uses the record's created_at (spec:187).
        remaining_generations = set()
        images_root = data_dir / "images"
        if images_root.is_dir():
            for path in images_root.rglob("*"):
                if not path.is_file():
                    continue
                relative = path.relative_to(images_root)
                generation_id = relative.parts[1] if len(relative.parts) >= 3 else None
                orphan = generation_id not in references["generation_ids"] and (
                    generation_id not in references["saved_generation_ids"]
                )
                created_at = references["generation_created"].get(generation_id)
                stale_unsaved = (
                    generation_id in references["generation_ids"]
                    and generation_id not in references["saved_generation_ids"]
                    and created_at is not None
                    and int(created_at) < generation_cutoff
                )
                if orphan:
                    if _delete(path):
                        stats["orphans"] += 1
                elif stale_unsaved:
                    if _delete(path):
                        stats["generations"] += 1
                else:
                    if generation_id is not None:
                        remaining_generations.add((generation_id, relative.name))

        # 3. Creation and gallery copies with no remaining row are orphans. Match by
        #    normalized path first, then by stored ID so odd path formats are safe.
        for root_name, path_keys, id_key in (
            ("creations", references["creation_paths"], "creation_ids"),
            ("gallery", references["gallery_paths"], "gallery_ids"),
        ):
            root = data_dir / root_name
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if not path.is_file():
                    continue
                key = _file_key(data_dir, path)
                if key is None:
                    continue
                if key in path_keys:
                    continue
                if path.stem in references[id_key]:
                    continue
                if _delete(path):
                    stats["orphans"] += 1

        # 4. Thumbnails: referenced creations/gallery thumbs stay; a generation thumb
        #    only survives while its original image survives.
        thumbs_root = data_dir / "thumbs"
        if thumbs_root.is_dir():
            for path in thumbs_root.rglob("*"):
                if not path.is_file():
                    continue
                key = _file_key(data_dir, path)
                if key is None:
                    continue
                if key in references["creation_paths"] or key in references["gallery_paths"]:
                    continue
                name = path.name
                if name.startswith("creation_"):
                    creation_id = name[len("creation_"):].rsplit(".", 1)[0]
                    orphan = creation_id not in references["creation_ids"]
                elif name.startswith("gallery_"):
                    post_id = name[len("gallery_"):].rsplit(".", 1)[0]
                    orphan = post_id not in references["gallery_ids"]
                else:
                    stem = name.rsplit(".", 1)[0]
                    generation_id, _, index = stem.rpartition("_")
                    orphan = (
                        not generation_id
                        or (generation_id, f"{index}.png") not in remaining_generations
                    )
                if orphan and _delete(path):
                    stats["thumbs"] += 1

    # 5. Tidy up directories left empty by the deletions above.
    stats["dirs"] = _remove_empty_dirs(data_dir)
    return stats
