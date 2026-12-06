def test_init_db_creates_tables(tmp_path, monkeypatch):
    from app import db

    db_path = tmp_path / "test.db"
    db.init_db(db_path)
    tables = {r[0] for r in db.query(db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"users", "sessions", "generations", "creations", "gallery_posts", "usage", "audit_log"} <= tables


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_load_config_defaults(tmp_path):
    from app import config

    cfg = config.load_config(tmp_path / "missing.json")
    assert cfg["port"] == 7866
    assert cfg["retention_days"] == 7
    assert cfg["default_daily_limit"] == 50
    assert not (tmp_path / "missing.json").exists()
