import pytest
from flask.testing import FlaskClient


def test_get_decodes_query_once(
    client: FlaskClient, edge_requests: list[tuple[str, str, str]]
) -> None:
    response = client.get(
        "/v1/audio/speech?input=%E4%BD%A0%E5%A5%BD+%20C%2B%2B%20%252B"
    )
    assert response.status_code == 200
    assert response.mimetype == "audio/mpeg"
    assert response.data == b"ID3test audio"
    assert edge_requests == [("你好  C++ %2B", "zh-CN-XiaoxiaoNeural", "+0%")]


@pytest.mark.parametrize(
    ("options", "voice", "rate"),
    [
        ({"voice": "zh-CN-YunxiNeural"}, "zh-CN-YunxiNeural", "+0%"),
        ({"speed": "0.25"}, "zh-CN-XiaoxiaoNeural", "-75%"),
        ({"speed": "4.0"}, "zh-CN-XiaoxiaoNeural", "+300%"),
        (
            {"model": "tts-1", "voice": "zh-CN-YunxiNeural", "speed": "1.2"},
            "zh-CN-YunxiNeural",
            "+20%",
        ),
    ],
)
def test_danmaku_sets_voice_and_speed_independently(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    options: dict[str, str],
    voice: str,
    rate: str,
) -> None:
    text = "弹幕：  彈幕:\n来了"
    response = client.get("/v1/audio/speech", query_string={"input": text, **options})
    assert response.status_code == 200
    assert edge_requests == [(text, voice, rate)]


@pytest.mark.parametrize(
    ("query", "param"),
    [
        ("", "input"),
        ("input=", "input"),
        ("input=+%09", "input"),
        ("input=%24TTSTEXT", "input"),
        ("input=test&model=tts-1-custom", "model"),
        ("input=test&ruleset=custom", "ruleset"),
        ("input=test&voice=yunxi", "voice"),
        ("input=test&voice=", "voice"),
        ("input=test&speed=", "speed"),
        ("input=test&speed=fast", "speed"),
        ("input=test&speed=0.24", "speed"),
        ("input=test&speed=4.01", "speed"),
        ("input=test&speed=NaN", "speed"),
    ],
)
def test_danmaku_rejects_invalid_query(
    client: FlaskClient,
    edge_requests: list[tuple[str, str, str]],
    query: str,
    param: str,
) -> None:
    response = client.get(f"/v1/audio/speech?{query}")
    assert response.status_code == 400
    error = response.get_json()["error"]
    assert error["param"] == param
    assert error["type"] == "invalid_request_error"
    assert error["message"]
    assert edge_requests == []
