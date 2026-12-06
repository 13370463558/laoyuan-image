import copy
import json
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"

DEFAULTS = {
    "port": 7866,
    "mcp_url": "http://127.0.0.1:3425/mcp/magpie/image",
    "default_model": "workbuddy-ai/hy-image-3.5",
    "allowed_models": [
        "workbuddy-ai/hy-image-3.5",
        "workbuddy/hunyuan-image-alpha",
        "hhj/agnes-image-2.5-flash",
        "qwen/qwen-image-3.0",
    ],
    "retention_days": 7,
    "default_daily_limit": 50,
    "generation_concurrency": 2,
    "max_reference_images": 4,
    "max_upload_mb": 10,
    "session_days": 7,
}


def load_config(path=None):
    """Load data/config.json, falling back to DEFAULTS when it is missing.

    The config file is never created implicitly.
    """
    config_path = Path(path) if path is not None else CONFIG_PATH
    config = copy.deepcopy(DEFAULTS)
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as handle:
            config.update(json.load(handle))
    return config
