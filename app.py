import argparse
import logging
from pathlib import Path
from threading import Thread
from typing import cast

from flask import Flask
from flask.json.provider import DefaultJSONProvider
from werkzeug.serving import WSGIRequestHandler, make_server

from speech.config import ConfigStore
from speech.routes.openai_compat import openai_compat
from speech.sources import RecentRequests
from speech.terminal import VoxRelay


def create_app(data_root: Path) -> Flask:
    api = Flask(__name__)
    api.config["CORS_ALLOWED_ORIGINS"] = (
        "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp",
    )
    api.extensions["recent_requests"] = RecentRequests()
    api.config["CONFIG_STORE"] = ConfigStore(
        data_root / "config" / "settings.toml", api.logger
    )
    cast(DefaultJSONProvider, api.json).ensure_ascii = False
    api.logger.setLevel(logging.INFO)
    api.register_blueprint(openai_compat)
    return api


app = create_app(Path(__file__).resolve().parent)


class RequestHandler(WSGIRequestHandler):
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # The application records requests and results at the selected level.
        pass


def main(api: Flask = app, terminal: type[VoxRelay] = VoxRelay) -> None:
    parser = argparse.ArgumentParser(description="VoxRelay 语音中转")
    parser.add_argument("--debug", action="store_true", help="显示请求和合成参数")
    parser.add_argument("--no-color", action="store_true", help="关闭日志着色")
    args = parser.parse_args()
    with make_server(
        "127.0.0.1", 1234, api, threaded=True, request_handler=RequestHandler
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            terminal(api, debug=args.debug, color=not args.no_color).run()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
