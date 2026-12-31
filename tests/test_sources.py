from pathlib import Path

import pytest
from flask.testing import FlaskClient

PATH = "/v1/audio/speech"
TEXT = "弹幕：  欢迎来到 C++ 直播间！"
RAW = (TEXT, "zh-CN-XiaoxiaoNeural", "+0%")
LIVE = ("旦幕 欢迎来到 C++ 直播间！", "zh-CN-XiaoxiaoNeural", "+20%")


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, LIVE),
        ({"X-VoxRelay-Source": "reader"}, LIVE),
        ({"X-VoxRelay-Source": "unknown"}, LIVE),
        ({"User-Agent": "Other/2"}, RAW),
        ({"Origin": "https://example.org"}, RAW),
        ({"X-Device": "B"}, RAW),
        ({"X-Device": "B", "X-VoxRelay-Source": "studio"}, RAW),
    ],
)
def test_all_conditions_and_no_name_override(
    config_path: Path, client: FlaskClient, edge_requests, headers, expected
):
    config_path.write_text(
        """
[[sources]]
name = "studio"
method = "GET"
origin = "https://live.test"
user_agent = "Stream"
headers = { X-Device = "A" }
ruleset = "弹幕"

[[sources]]
name = "another"
method = "GET"
origin = "https://live.test"
user_agent = "Stream"
headers = { X-Device = "A" }
""",
        encoding="utf8",
    )
    for version in ("1.0", "2.1"):
        response = client.get(
            PATH,
            query_string={"input": TEXT},
            headers={
                "Origin": "https://live.test",
                "User-Agent": f"Stream/{version} (Windows)",
                "X-Device": "A",
                **headers,
            },
        )
        assert response.data == b"ID3test audio"
    assert edge_requests == [expected]


def test_binding_survives_restart_then_unregisters(
    client: FlaskClient, config_path: Path, edge_requests, caplog, monkeypatch
):
    from dataclasses import replace

    from speech.config import ConfigStore
    from speech.sources import Source

    store = client.application.config["CONFIG_STORE"]

    def check(get_label):
        caplog.clear()
        assert client.get(PATH, query_string={"input": TEXT}).data == b"ID3test audio"
        assert get_label in caplog.text
        caplog.clear()
        assert (
            client.post(
                PATH,
                json={"input": TEXT, "model": "tts-1"},
                headers={
                    "Origin": "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp",
                    "Authorization": "Bearer test",
                },
            ).data
            == b"ID3test audio"
        )
        assert "[通用] " + TEXT in caplog.text

    check("[通用] " + TEXT)
    saved = replace(
        store.load(),
        sources=(Source("直播间", "弹幕", method="GET"), Source("朗读", method="POST")),
    )
    store.save(saved)
    check("直播间 [弹幕] " + LIVE[0])
    store = ConfigStore(config_path)
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", store)
    check("直播间 [弹幕] " + LIVE[0])
    store.save(replace(saved, sources=()))
    check("[通用] " + TEXT)
    assert edge_requests == [RAW, LIVE]


def test_switch_default_preserves_fixed_binding_and_order(
    client: FlaskClient, config_path: Path, edge_requests, caplog
):
    from dataclasses import replace

    config_path.write_text(
        """
[[sources]]
name = "fixed" # 固定
ruleset = "通用"
headers = { X-Device = "A" }

[[sources]]
name = "follow"
method = "GET"
""",
        encoding="utf8",
    )
    store = client.application.config["CONFIG_STORE"]
    settings = store.load()
    fixed, follow = settings.sources
    store.save(replace(settings, default="弹幕"))

    def speak(device, label):
        caplog.clear()
        assert (
            client.get(
                PATH, query_string={"input": TEXT}, headers={"X-Device": device}
            ).status_code
            == 200
        )
        assert label in caplog.text

    speak("A", "fixed [通用]")
    speak("B", "follow [弹幕]")
    store.save(replace(settings, default="弹幕", sources=(follow, fixed)))
    speak("A", "follow [弹幕]")
    assert "# 固定" in config_path.read_text("utf8")
    assert edge_requests == [RAW, LIVE]


def test_custom_headers_share_ruleset(client: FlaskClient, edge_requests, caplog):
    from dataclasses import replace

    from speech.sources import Source

    store = client.application.config["CONFIG_STORE"]
    store.save(
        replace(
            store.load(),
            sources=(
                Source("manual", "弹幕", headers=(("X-VoxRelay-Source", "custom"),)),
                Source("device", "弹幕", headers=(("X-Device", "A"),)),
            ),
        )
    )
    for headers, label in [
        ({}, "[通用]"),
        ({"x-device": "A"}, "device [弹幕]"),
        ({"X-VoxRelay-Source": "manual"}, "未登记 [通用]"),
        ({"X-VoxRelay-Source": "custom"}, "manual [弹幕]"),
    ]:
        caplog.clear()
        assert (
            client.get(PATH, query_string={"input": TEXT}, headers=headers).status_code
            == 200
        )
        assert label in caplog.text
    assert edge_requests == [RAW, LIVE]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_query_source_and_header_are_independent(
    method, client, edge_requests, config_path, caplog
):
    config_path.write_text(
        """
[[sources]]
name="弹幕机"
_source="room"
headers={X-VoxRelay-Source="abc123"}
ruleset="弹幕"
[[sources]]
name="后备"
_source="room"
""",
        encoding="utf8",
    )
    for query, header, expected in [
        ("room", "abc123", "弹幕机 [弹幕]"),
        ("room", "other", "后备 [通用]"),
        ("else", "abc123", "未登记 [通用]"),
    ]:
        caplog.clear()
        response = client.open(
            PATH,
            method=method,
            query_string={
                "_source": query,
                **({"input": TEXT} if method == "GET" else {}),
            },
            json={"input": TEXT, "model": "tts-1"} if method == "POST" else None,
            headers={"X-VoxRelay-Source": header},
        )
        assert response.status_code == 200
        assert expected in caplog.text
        assert "abc123" not in caplog.text
    assert (
        client.post(
            PATH, json={"input": TEXT, "model": "tts-1", "_source": "room"}
        ).status_code
        == 400
    )


def test_order_and_full_user_agent():
    from werkzeug.datastructures import Headers

    from speech.sources import RecentRequests, Source, match_source

    entry = RecentRequests().record(
        "GET", Headers({"User-Agent": "Mozilla/5.0 (Chat/1)"}), "text"
    )
    broad = Source("broad", method="GET")
    narrow = Source("narrow", method="GET", user_agent="Chat")
    assert match_source((broad, narrow), entry) == broad
    assert match_source((narrow, broad), entry) == narrow
    for pattern in ("=Chat", "Chat*", "Ch.t"):
        assert match_source((Source("no", user_agent=pattern),), entry) is None
    exact = Source("exact", user_agent="=Mozilla/5.0 (Chat/1)")
    assert match_source((exact,), entry) == exact
