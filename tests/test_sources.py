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
        ({"X-VoxRelay-Source": "reader"}, RAW),
        ({"X-VoxRelay-Source": "unknown"}, RAW),
        ({"User-Agent": "Other/2"}, RAW),
        ({"Origin": "https://example.org"}, RAW),
        ({"X-Device": "B"}, RAW),
        ({"X-Device": "B", "X-VoxRelay-Source": "studio"}, LIVE),
    ],
)
def test_most_specific_then_first_unless_named(
    tmp_path: Path, client: FlaskClient, edge_requests, headers, expected
):
    (tmp_path / "voxrelay.toml").write_text(
        """
[[sources]]
name = "reader"
method = "GET"

[[sources]]
name = "studio"
method = "GET"
origin = "https://live.test"
product = "Stream"
headers = { X-Device = "A" }
ruleset = "弹幕"

[[sources]]
name = "another"
method = "GET"
origin = "https://live.test"
product = "Stream"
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
    client: FlaskClient, tmp_path: Path, edge_requests, caplog, monkeypatch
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
        assert "[默认] " + TEXT in caplog.text

    check("[默认] " + TEXT)
    saved = replace(
        store.load(),
        sources=(Source("直播间", "弹幕", method="GET"), Source("朗读", method="POST")),
    )
    store.save(saved)
    check("直播间 [弹幕] " + LIVE[0])
    store = ConfigStore(tmp_path / "voxrelay.toml")
    monkeypatch.setitem(client.application.config, "CONFIG_STORE", store)
    check("直播间 [弹幕] " + LIVE[0])
    store.save(replace(saved, sources=()))
    check("[默认] " + TEXT)
    assert edge_requests == [RAW, LIVE]


def test_switch_default_preserves_fixed_binding_and_order(
    client: FlaskClient, tmp_path: Path, edge_requests, caplog
):
    from dataclasses import replace

    path = tmp_path / "voxrelay.toml"
    path.write_text(
        """
[[sources]]
name = "fixed" # 固定
ruleset = "默认"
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

    speak("A", "fixed [默认]")
    speak("B", "follow [弹幕]")
    store.save(replace(settings, default="弹幕", sources=(follow, fixed)))
    speak("A", "follow [弹幕]")
    assert "# 固定" in path.read_text("utf8")
    assert edge_requests == [RAW, LIVE]


def test_custom_header_and_explicit_only_share_ruleset(
    client: FlaskClient, edge_requests, caplog
):
    from dataclasses import replace

    from speech.sources import Source

    store = client.application.config["CONFIG_STORE"]
    store.save(
        replace(
            store.load(),
            sources=(
                Source("manual", "弹幕"),
                Source("device", "弹幕", headers=(("X-Device", "A"),)),
            ),
        )
    )
    for headers, label in [
        ({}, "[默认]"),
        ({"x-device": "A"}, "device [弹幕]"),
        ({"X-VoxRelay-Source": "manual"}, "manual [弹幕]"),
    ]:
        caplog.clear()
        assert (
            client.get(PATH, query_string={"input": TEXT}, headers=headers).status_code
            == 200
        )
        assert label in caplog.text
    assert edge_requests == [RAW, LIVE]
