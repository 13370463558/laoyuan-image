import io
import json
import time

import pytest
from PIL import Image

from app import db, storage


def _csrf(client):
    return {"X-CSRF-Token": client.cookies.get("ly_csrf")}


@pytest.fixture
def succeeded_generation_with_two_images(db_path, data_dir):
    db.init_db(db_path)
    generation_id = "gen-two"
    for index, color in enumerate([(200, 160, 90), (90, 160, 200)]):
        buffer = io.BytesIO()
        Image.new("RGB", (64, 64), color).save(buffer, format="PNG")
        storage.save_generation_image(
            data_dir, "u-carol", generation_id, index, buffer.getvalue(), max_upload_mb=10
        )
    files = [f"images/u-carol/{generation_id}/{i}.png" for i in range(2)]
    now = int(time.time())
    db.execute(
        db_path,
        "INSERT INTO generations (id, user_id, prompt, model, size, resolution, "
        "quality, n, status, result_files, created_at, finished_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            generation_id,
            "u-carol",
            "a red fox",
            "workbuddy-ai/hy-image-3.5",
            "1024x1024",
            "1K",
            "high",
            2,
            "succeeded",
            json.dumps(files),
            now,
            now,
        ),
    )
    return generation_id


def test_publish_creation_copies_independent_file(
    user_client, saved_creation, data_dir
):
    r = user_client.post(
        "/api/gallery",
        json={"creation_id": saved_creation["id"]},
        headers=_csrf(user_client),
    )
    assert r.status_code == 200, r.text
    post = r.json()

    copied = data_dir / "gallery" / f"{post['id']}.png"
    thumb = data_dir / "thumbs" / f"gallery_{post['id']}.webp"
    assert copied.is_file()
    assert thumb.is_file()
    assert post["params"]["n"] == 1

    # 删除 creation 后，画廊图片仍可访问
    user_client.delete(
        f"/api/creations/{saved_creation['id']}", headers=_csrf(user_client)
    )
    assert user_client.get(f"/media/gallery/{post['id']}").status_code == 200
    assert user_client.get(f"/media/gallery/{post['id']}/thumb").status_code == 200


def test_gallery_requires_login(client):
    assert client.get("/api/gallery").status_code == 401
    assert client.get("/media/gallery/whatever").status_code == 401


def test_gallery_list_contains_prompt(user_client, published_gallery):
    items = user_client.get("/api/gallery").json()["items"]
    assert items[0]["prompt"] == published_gallery["prompt"]
    assert items[0]["username"] == "carol"


def test_other_user_can_view_post_to_copy_prompt(
    user_client, other_user_client, published_gallery
):
    response = other_user_client.get(f"/api/gallery/{published_gallery['id']}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prompt"] == published_gallery["prompt"]
    assert body["username"] == "carol"
    assert other_user_client.get(published_gallery["url"]).status_code == 200
    assert other_user_client.get(published_gallery["thumb_url"]).status_code == 200


def test_owner_can_unpublish(user_client, published_gallery):
    response = user_client.delete(
        f"/api/gallery/{published_gallery['id']}", headers=_csrf(user_client)
    )
    assert response.status_code == 200
    assert user_client.get("/api/gallery").json()["items"] == []


def test_other_user_cannot_delete_gallery(
    user_client, other_user_client, published_gallery
):
    response = other_user_client.delete(
        f"/api/gallery/{published_gallery['id']}", headers=_csrf(other_user_client)
    )
    assert response.status_code == 403
    assert user_client.get("/api/gallery").json()["items"]


def test_publish_and_delete_require_csrf(user_client, saved_creation, published_gallery):
    assert (
        user_client.post(
            "/api/gallery", json={"creation_id": saved_creation["id"]}
        ).status_code
        == 403
    )
    assert user_client.delete(f"/api/gallery/{published_gallery['id']}").status_code == 403


def test_admin_can_hide_gallery(
    admin_client, user_client, other_user_client, published_gallery
):
    response = admin_client.patch(
        f"/api/admin/gallery/{published_gallery['id']}",
        json={"status": "hidden"},
        headers=_csrf(admin_client),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "hidden"

    assert user_client.get("/api/gallery").json()["items"] == []
    assert (
        other_user_client.get(f"/media/gallery/{published_gallery['id']}").status_code
        == 404
    )
    assert user_client.get(f"/media/gallery/{published_gallery['id']}").status_code == 200
    admin_items = admin_client.get("/api/admin/gallery").json()["items"]
    assert [item["id"] for item in admin_items] == [published_gallery["id"]]
    assert admin_items[0]["status"] == "hidden"

    # 管理员可以恢复发布
    restored = admin_client.patch(
        f"/api/admin/gallery/{published_gallery['id']}",
        json={"status": "published"},
        headers=_csrf(admin_client),
    )
    assert restored.status_code == 200
    assert user_client.get("/api/gallery").json()["items"]


def test_admin_patch_unknown_gallery_is_404(admin_client):
    response = admin_client.patch(
        "/api/admin/gallery/whatever", json={}, headers=_csrf(admin_client)
    )
    assert response.status_code == 404


def test_publish_generation_and_cursor_pagination(
    user_client, succeeded_generation, db_path
):
    from app import db

    post_ids = []
    for _ in range(3):
        response = user_client.post(
            "/api/gallery",
            json={"generation_id": succeeded_generation},
            headers=_csrf(user_client),
        )
        assert response.status_code == 200, response.text
        post_ids.append(response.json()["id"])
        assert response.json()["params"]["n"] == 1
    db.execute(
        db_path,
        "UPDATE gallery_posts SET created_at = ?",
        (int(__import__("time").time()),),
    )

    first = user_client.get("/api/gallery", params={"limit": 2}).json()
    assert len(first["items"]) == 2
    assert first["next_cursor"]

    second = user_client.get(
        "/api/gallery", params={"limit": 2, "cursor": first["next_cursor"]}
    ).json()
    assert len(second["items"]) == 1
    assert second["next_cursor"] is None

    seen = [item["id"] for item in first["items"] + second["items"]]
    assert sorted(seen) == sorted(post_ids)
    assert len(set(seen)) == 3


def test_publish_requires_source(user_client):
    response = user_client.post("/api/gallery", json={}, headers=_csrf(user_client))
    assert response.status_code == 400


def test_publish_generation_index_selects_second_image(
    user_client, succeeded_generation_with_two_images, data_dir
):
    generation_id = succeeded_generation_with_two_images
    response = user_client.post(
        "/api/gallery",
        json={"generation_id": generation_id, "index": 1},
        headers=_csrf(user_client),
    )
    assert response.status_code == 200, response.text
    post = response.json()
    copied = data_dir / "gallery" / f"{post['id']}.png"
    second = data_dir / "images" / "u-carol" / generation_id / "1.png"
    assert copied.read_bytes() == second.read_bytes()


def test_publish_generation_index_out_of_range_is_not_ready(
    user_client, succeeded_generation_with_two_images
):
    response = user_client.post(
        "/api/gallery",
        json={"generation_id": succeeded_generation_with_two_images, "index": 5},
        headers=_csrf(user_client),
    )
    assert response.status_code == 409
