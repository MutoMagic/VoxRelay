from collections.abc import AsyncGenerator
from pathlib import Path

import edge_tts
import pytest
from edge_tts.typing import TTSChunk
from flask.testing import FlaskClient

from app import app
from speech import speech_synthesis
from speech.config import ConfigStore
from speech.rules import RuleSet
from speech.sources import RecentRequests


@pytest.fixture
def config_path(tmp_path: Path) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    return directory / "settings.toml"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, config_path: Path) -> FlaskClient:
    monkeypatch.setitem(
        app.config, "CONFIG_STORE", ConfigStore(config_path, app.logger)
    )
    monkeypatch.setattr(speech_synthesis, "CACHE_STORE", {})
    monkeypatch.setitem(app.extensions, "recent_requests", RecentRequests())
    return app.test_client()


@pytest.fixture
def edge_requests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    requests: list[tuple[str, str, str]] = []

    class StubCommunicate(edge_tts.Communicate):
        def __init__(self, text: str, voice: str, *, rate: str) -> None:
            super().__init__(text, voice, rate=rate)
            requests.append((text, voice, rate))

        async def stream(self) -> AsyncGenerator[TTSChunk, None]:
            yield {"type": "SentenceBoundary", "text": "test"}
            yield {"type": "audio", "data": b"ID3test "}
            yield {"type": "audio", "data": b"audio"}

    monkeypatch.setattr(edge_tts, "Communicate", StubCommunicate)
    return requests


@pytest.fixture
def use_ruleset(client: FlaskClient):
    from dataclasses import replace

    def apply(rule: RuleSet) -> None:
        store = client.application.config["CONFIG_STORE"]
        settings = store.load()
        store.save(
            replace(
                settings,
                default=rule.name,
                rulesets={**settings.rulesets, rule.name: rule},
            )
        )

    return apply
