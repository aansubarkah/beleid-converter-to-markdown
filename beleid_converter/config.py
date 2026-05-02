from __future__ import annotations
import json
from dataclasses import dataclass, asdict
from pathlib import Path

CONFIG_PATH = Path("config.json")

DEFAULT_PROMPT = (
    "Convert this page to clean GitHub-flavored Markdown. "
    "Preserve headings, lists, and tables. "
    "Do not add commentary. "
    "Do not wrap output in code fences. "
    "Output only the markdown."
)

DEFAULT_MODEL = "qwen/qwen3.5-397b-a17b"

MODEL_PRESETS = [
    "qwen/qwen3.5-397b-a17b",
]


@dataclass
class Config:
    api_key: str = ""
    model: str = DEFAULT_MODEL
    dpi: int = 150
    concurrency: int = 5
    retries: int = 5
    prompt: str = DEFAULT_PROMPT
    last_input_dir: str = ""

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Config":
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls()
        defaults = asdict(cls())
        merged = {**defaults, **{k: v for k, v in data.items() if k in defaults}}
        return cls(**merged)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
