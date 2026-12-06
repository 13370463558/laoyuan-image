import json
import os
import time
from pathlib import Path

import pytest
from PIL import Image


def test_safe_join_rejects_traversal(tmp_path):
    from app.storage import safe_join

    with pytest.raises(ValueError):
        safe_join(tmp_path, "..", "etc", "passwd")


def test_safe_join_rejects_absolute(tmp_path):
    from app.storage import safe_join

    with pytest.raises(ValueError):
        safe_join(tmp_path, "/etc/passwd")


def test_safe_join_allows_nested(tmp_path):
    from app.storage import safe_join

    joined = safe_join(tmp_path, "uploads", "user1", "x.png")
    assert joined == (tmp_path / "uploads" / "user1" / "x.png").resolve()


def test_save_generation_image_writes_png_and_thumb(tmp_path, sample_png_bytes):
    from app.storage import save_generation_image

    saved = save_generation_image(tmp_path, "user1", "gen1", 0, sample_png_bytes, max_upload_mb=10)

    assert saved.file_path.exists() and saved.thumb_path.exists()
    assert saved.file_path.suffix == ".png"
    assert saved.thumb_path.suffix == ".webp"
    assert (saved.width, saved.height) == (64, 64)

    with Image.open(saved.file_path) as png:
        assert png.format == "PNG"
    with Image.open(saved.thumb_path) as thumb:
        assert thumb.format == "WEBP"
        assert max(thumb.size) <= 512


def test_save_generation_image_rejects_non_image(tmp_path):
    from app.storage import save_generation_image

    with pytest.raises(ValueError):
        save_generation_image(tmp_path, "user1", "gen1", 0, b"not an image", max_upload_mb=10)


def test_save_generation_image_rejects_oversize(tmp_path, sample_png_bytes):
    from app.storage import save_generation_image

    with pytest.raises(ValueError):
        save_generation_image(tmp_path, "user1", "gen1", 0, sample_png_bytes, max_upload_mb=0)


def test_copy_file_is_atomic(tmp_path, sample_png_bytes):
    from app.storage import copy_file

    src = tmp_path / "src.png"
    src.write_bytes(sample_png_bytes)
    dst = tmp_path / "nested" / "dst.png"

    copy_file(src, dst)

    assert dst.read_bytes() == sample_png_bytes
    assert not list(dst.parent.glob("*.tmp"))


def test_copy_to_creations_and_gallery(tmp_path, sample_png_bytes):
    from app.storage import copy_to_creations, copy_to_gallery

    src = tmp_path / "images" / "u1" / "g1" / "0.png"
    src.parent.mkdir(parents=True)
    src.write_bytes(sample_png_bytes)

    creation = copy_to_creations(tmp_path, "c1", src)
    assert creation.file_path == (tmp_path / "creations" / "c1.png").resolve()
    assert creation.thumb_path == (tmp_path / "thumbs" / "creation_c1.webp").resolve()
    assert creation.file_path.exists() and creation.thumb_path.exists()
    assert (creation.width, creation.height) == (64, 64)

    post = copy_to_gallery(tmp_path, "p1", creation.file_path)
    assert post.file_path == (tmp_path / "gallery" / "p1.png").resolve()
    assert post.thumb_path == (tmp_path / "thumbs" / "gallery_p1.webp").resolve()
    assert post.file_path.exists() and post.thumb_path.exists()


def _write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _age(path, seconds):
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


def _insert_generation(db_path, generation_id, now):
    from app import db

    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, n, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (generation_id, "u1", "p", "m", 1, "succeeded", now),
    )


def test_cleanup_files_removes_stale_and_orphans(tmp_path, sample_png_bytes):
    from app import db
    from app.storage import cleanup_files

    db_path = tmp_path / "app.db"
    db.init_db(db_path)
    now = int(time.time())
    old = 2 * 86400

    old_upload = tmp_path / "uploads" / "u1" / "old.bin"
    fresh_upload = tmp_path / "uploads" / "u1" / "fresh.bin"
    _write(old_upload)
    _write(fresh_upload)
    _age(old_upload, old)

    # genA: record exists, never saved as a creation, stale -> deleted.
    # genB: record exists and is saved as a creation, stale -> kept.
    # genC: no record -> orphan, deleted.
    _insert_generation(db_path, "genA", now)
    _insert_generation(db_path, "genB", now)
    gen_a = tmp_path / "images" / "u1" / "genA" / "0.png"
    gen_b = tmp_path / "images" / "u1" / "genB" / "0.png"
    gen_c = tmp_path / "images" / "u1" / "genC" / "0.png"
    for path in (gen_a, gen_b, gen_c):
        _write(path, sample_png_bytes)
        _age(path, old)
    thumb_a = tmp_path / "thumbs" / "genA_0.webp"
    thumb_b = tmp_path / "thumbs" / "genB_0.webp"
    _write(thumb_a, b"thumb")
    _write(thumb_b, b"thumb")

    keep_creation = tmp_path / "creations" / "c1.png"
    keep_thumb = tmp_path / "thumbs" / "creation_c1.webp"
    _write(keep_creation, sample_png_bytes)
    _write(keep_thumb, b"thumb")
    db.execute(
        db_path,
        "INSERT INTO creations (id, user_id, generation_id, file_path, thumb_path,"
        " prompt, saved_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("c1", "u1", "genB", str(keep_creation), str(keep_thumb), "p", now, now + 7 * 86400),
    )

    orphan_creation = tmp_path / "creations" / "dead.png"
    orphan_thumb = tmp_path / "thumbs" / "creation_dead.webp"
    _write(orphan_creation, sample_png_bytes)
    _write(orphan_thumb, b"thumb")

    stats = cleanup_files(db_path, tmp_path, now=now)

    assert not old_upload.exists()
    assert fresh_upload.exists()
    assert not gen_a.exists() and not thumb_a.exists()
    assert not gen_c.exists()
    assert gen_b.exists() and thumb_b.exists()
    assert keep_creation.exists() and keep_thumb.exists()
    assert not orphan_creation.exists() and not orphan_thumb.exists()
    assert not (tmp_path / "images" / "u1" / "genA").exists()
    assert not (tmp_path / "images" / "u1" / "genC").exists()
    assert stats["uploads"] == 1
    assert stats["generations"] == 1
    assert stats["orphans"] == 2
    assert stats["thumbs"] == 2
    assert stats["dirs"] >= 2


def test_cleanup_files_keeps_fresh_data(tmp_path, sample_png_bytes):
    from app import db
    from app.storage import cleanup_files, save_generation_image

    db_path = tmp_path / "app.db"
    db.init_db(db_path)
    saved = save_generation_image(tmp_path, "u1", "gen1", 0, sample_png_bytes, max_upload_mb=10)
    _insert_generation(db_path, "gen1", int(time.time()))
    fresh_upload = tmp_path / "uploads" / "u1" / "fresh.bin"
    _write(fresh_upload)

    stats = cleanup_files(db_path, tmp_path)

    assert saved.file_path.exists() and saved.thumb_path.exists()
    assert fresh_upload.exists()
    assert sum(stats.values()) == 0
