import pytest
from flask.testing import FlaskClient

from speech.rules import DANMAKU, Replace, RuleSet


def test_ruleset_changes_speech_and_reuses_only_matching_audio(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    tmp_path,
) -> None:
    original = "弹幕：  欢迎来到 C++ 直播间！"
    spoken = "旦幕 欢迎来到 C++ 直播间！"
    path = "/v1/audio/speech"
    assert client.get(path, query_string={"input": original}).status_code == 200
    (tmp_path / "voxrelay.toml").write_text(
        '[[sources]]\nname = "直播间"\nmethod = "GET"\nruleset = "弹幕"',
        encoding="utf8",
    )
    for text in (original, "彈幕:\n欢迎来到 C++ 直播间！", spoken):
        response = client.get(path, query_string={"input": text})
        assert response.data == b"ID3test audio"
    assert edge_requests == [
        (original, "zh-CN-XiaoxiaoNeural", "+0%"),
        (spoken, "zh-CN-XiaoxiaoNeural", "+20%"),
    ]


@pytest.mark.parametrize(
    ("ruleset", "options", "voice", "rate"),
    [
        (DANMAKU, {"voice": "zh-CN-YunxiNeural"}, "zh-CN-YunxiNeural", "+20%"),
        (DANMAKU, {"speed": 1}, "zh-CN-XiaoxiaoNeural", "+0%"),
        (
            DANMAKU,
            {"voice": "zh-CN-YunxiNeural", "speed": 0.9},
            "zh-CN-YunxiNeural",
            "-10%",
        ),
        (RuleSet("朗读", voice="zh-CN-YunxiNeural"), {}, "zh-CN-YunxiNeural", "+0%"),
    ],
)
def test_request_overrides_each_ruleset_default_independently(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    use_ruleset,
    tmp_path,
    ruleset: RuleSet,
    options: dict[str, object],
    voice: str,
    rate: str,
) -> None:
    if ruleset == DANMAKU:
        (tmp_path / "voxrelay.toml").write_text(
            '[[sources]]\nname = "直播间"\nmethod = "GET"\nruleset = "弹幕"',
            encoding="utf8",
        )
        response = client.get(
            "/v1/audio/speech", query_string={"input": "欢迎", **options}
        )
    else:
        use_ruleset(ruleset)
        response = client.post(
            "/v1/audio/speech", json={"model": "tts-1", "input": "欢迎", **options}
        )
    assert response.status_code == 200
    assert edge_requests == [("欢迎", voice, rate)]


def test_strict_mode_stops_at_failed_step_before_synthesis(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    use_ruleset,
) -> None:
    steps = (Replace("甲", "乙"), Replace("", "无效"), Replace("乙", "丙"))
    use_ruleset(RuleSet("读音", steps, strict=True))
    response = client.get("/v1/audio/speech", query_string={"input": "甲"})
    assert response.status_code == 500
    assert "第 2 步" in response.get_json()["error"]["message"]
    assert edge_requests == []

    use_ruleset(RuleSet("读音", steps))
    assert (
        client.get("/v1/audio/speech", query_string={"input": "甲"}).status_code == 200
    )
    assert edge_requests == [("丙", "zh-CN-XiaoxiaoNeural", "+0%")]


@pytest.mark.parametrize("text", ["： :", "：$TTSTEXT"])
def test_danmaku_requires_speakable_text_after_processing(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    use_ruleset,
    text: str,
) -> None:
    use_ruleset(DANMAKU)
    response = client.get("/v1/audio/speech", query_string={"input": text})
    assert response.status_code == 400
    assert response.get_json()["error"]["param"] == "input"
    assert edge_requests == []
