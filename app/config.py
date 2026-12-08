import copy
import json
import os
import tempfile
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


MODEL_LABELS = {
    "workbuddy-ai/hy-image-3.5": "混元图像 3.5",
    "workbuddy/hunyuan-image-alpha": "混元图像 Alpha",
    "hhj/agnes-image-2.5-flash": "Agnes 2.5 Flash",
    "qwen/qwen-image-3.0": "Qwen 图像 3.0",
    "insta/gpt-6-luna-image": "GPT-6 Luna Image",
    "minimax-code-global/MiniMax-Image": "MiniMax Image",
}


def model_label(model_id: str) -> str:
    """Return the display name for a model id, falling back to the id itself."""
    return MODEL_LABELS.get(model_id, model_id)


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


def save_config(path, updates: dict) -> dict:
    """Merge ``updates`` into the current config and write it atomically.

    Returns the full saved configuration. Only runtime settings live here;
    secrets stay in environment variables. The temporary file is created in the
    target directory so ``os.replace`` stays atomic on the same filesystem.
    """
    target = Path(path)
    config = load_config(target)
    config.update(updates or {})
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=".config-", suffix=".json"
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(config, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return config
