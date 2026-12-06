import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path


@pytest.fixture
def db_path(data_dir):
    return data_dir / "app.db"


@pytest.fixture
def app(db_path):
    from app.main import create_app

    return create_app(db_path=db_path)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def sample_png_bytes():
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 160, 90)).save(buffer, format="PNG")
    return buffer.getvalue()
