from flask import Blueprint, Response, current_app, jsonify, request
from flask.typing import ResponseReturnValue

from speech.rules import DEFAULT_VOICE, EDGE_VOICE_NAME, PreprocessingError, RuleSet
from speech.sources import match_source
from speech.speech_synthesis import InvalidVoice, SynthesisError, synthesize

openai_compat = Blueprint("openai_compat", __name__, url_prefix="/v1")

SPEECH_MODEL = "tts-1"
SPEECH_REQUEST_FIELDS = {
    "model",
    "input",
    "voice",
    "speed",
    "response_format",
    "stream_format",
    "instructions",
}


@openai_compat.before_request
def log_request() -> None:
    uri = (
        request.environ.get("RAW_URI")
        or request.environ.get("REQUEST_URI")
        or request.full_path
    )
    if request.method == "GET":
        current_app.logger.debug("GET %s", uri)
    elif request.method == "POST":
        current_app.logger.debug("POST %s %r", uri, request.get_json(silent=True))


@openai_compat.after_app_request
def allow_configured_origins(response: Response) -> Response:
    if request.path.startswith("/v1/"):
        response.vary.add("Origin")
        origin = request.headers.get("Origin")
        if origin and origin in current_app.config["CORS_ALLOWED_ORIGINS"]:
            response.headers["Access-Control-Allow-Origin"] = origin
            if request.method == "OPTIONS":
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = (
                    "Authorization, Content-Type"
                )
    return response


def openai_error(
    message: str,
    *,
    status: int = 400,
    param: str | None = None,
    error_type: str = "invalid_request_error",
    code: str | None = None,
) -> tuple[Response, int]:
    if status >= 500:
        current_app.logger.error("%s %s", status, message)
    else:
        current_app.logger.warning("%s %s", status, message)
    return (
        jsonify(
            error={"message": message, "type": error_type, "param": param, "code": code}
        ),
        status,
    )


@openai_compat.get("/models")
def list_models() -> Response:
    return jsonify(
        object="list",
        data=[
            {
                "id": SPEECH_MODEL,
                "object": "model",
                "created": 0,
                "owned_by": "edge-tts",
            }
        ],
    )


@openai_compat.route("/audio/speech", methods=["GET", "POST"])
def create_speech() -> ResponseReturnValue:
    payload: dict[str, object] | None
    if request.method == "POST":
        payload = request.get_json(silent=True)
    else:
        payload = dict(request.args)
        payload.pop("_source", None)
        payload.setdefault("model", SPEECH_MODEL)
        if "speed" in payload:
            payload["speed"] = request.args.get("speed", type=float)
    if not isinstance(payload, dict):
        return openai_error(
            "请将 Content-Type 设为 application/json，并发送 JSON 对象。"
        )

    for field in payload:
        if field not in SPEECH_REQUEST_FIELDS:
            return openai_error(
                f"不支持请求参数 '{field}'。", param=field, code="unknown_parameter"
            )

    if payload.get("model") != SPEECH_MODEL:
        return openai_error(f"请将语音模型设为 '{SPEECH_MODEL}'。", param="model")
    if "instructions" in payload:
        return openai_error(
            "当前语音模型不支持合成指令。",
            param="instructions",
            code="unsupported_parameter",
        )

    text = payload.get("input")
    if not isinstance(text, str) or not text.strip() or len(text) > 4096:
        return openai_error("请输入 1 至 4096 个字符的非空文本。", param="input")
    if text.strip() == "$TTSTEXT":
        return openai_error("请将 $TTSTEXT 替换为待播报文本。", param="input")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return openai_error("输入必须是有效的 Unicode 文本。", param="input")

    voice: str | None = None
    if "voice" in payload:
        raw_voice = payload["voice"]
        if isinstance(raw_voice, dict):
            return openai_error(
                "当前服务不支持自定义音色对象，请使用 Edge 音色名称。",
                param="voice",
                code="unsupported_value",
            )
        if not isinstance(raw_voice, str) or not raw_voice.strip():
            return openai_error(
                f"请指定 Edge 音色，例如 '{DEFAULT_VOICE}'。", param="voice"
            )
        voice = raw_voice.strip()
        if EDGE_VOICE_NAME.fullmatch(voice) is None:
            return openai_error(
                f"请指定完整的 Edge 音色名，例如 '{DEFAULT_VOICE}'。",
                param="voice",
                code="unsupported_value",
            )

    if payload.get("response_format", "mp3") != "mp3":
        return openai_error(
            "当前服务仅支持 MP3 音频。",
            param="response_format",
            code="unsupported_value",
        )
    if payload.get("stream_format", "audio") != "audio":
        return openai_error(
            "当前模型仅支持 'audio' 流式响应格式。",
            param="stream_format",
            code="unsupported_value",
        )

    rate = None
    if "speed" in payload:
        speed = payload["speed"]
        if (
            isinstance(speed, bool)
            or not isinstance(speed, (int, float))
            or not 0.25 <= speed <= 4.0
        ):
            return openai_error("语速必须是 0.25 至 4.0 范围内的数值。", param="speed")
        rate = f"{round((speed - 1) * 100):+d}%"

    try:
        settings = current_app.config["CONFIG_STORE"].load()
        entry = current_app.extensions["recent_requests"].record(
            request.method, request.headers, text, request.args.get("_source")
        )
        source = match_source(settings.sources, entry, current_app.logger)
        selected = source.ruleset if source else None
        ruleset: RuleSet = settings.rulesets[selected or settings.default]
        text, voice, rate = settings.prepare(ruleset, text, voice, rate)
        if not text.strip() or text.strip() == "$TTSTEXT":
            return openai_error("预处理后没有可播报的文本。", param="input")
        audio = synthesize(text, voice, rate)
    except PreprocessingError as exc:
        return openai_error(
            str(exc), status=500, error_type="server_error", code="preprocessing_failed"
        )
    except InvalidVoice:
        return openai_error(
            f"当前服务不支持此音色，请使用 Edge 音色，例如 '{DEFAULT_VOICE}'。",
            param="voice",
            code="unsupported_value",
        )
    except SynthesisError as exc:
        if exc.upstream_status == 429:
            return openai_error(
                "微软 Edge 语音服务已限流，请稍后重试。",
                status=429,
                error_type="rate_limit_error",
                code="rate_limit_exceeded",
            )
        return openai_error(
            "微软 Edge 未能生成音频。", status=502, error_type="server_error"
        )

    client = source.name if source else "未登记"
    current_app.logger.debug("%s %s", voice, rate)
    current_app.logger.info("%s [%s] %s", client, ruleset.name, text)
    return Response(audio, mimetype="audio/mpeg")
