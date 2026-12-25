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

app = Flask(__name__)
app.config["CORS_ALLOWED_ORIGINS"] = (
    "chrome-extension://hdhinadidafjejdhmfkjgnolgimiaplp",
)
app.extensions["recent_requests"] = RecentRequests()
app.config["CONFIG_STORE"] = ConfigStore(
    Path(app.root_path) / "config" / "settings.toml", app.logger
)
cast(DefaultJSONProvider, app.json).ensure_ascii = False
app.logger.setLevel(logging.INFO)
app.register_blueprint(openai_compat)


class RequestHandler(WSGIRequestHandler):
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # The application records requests and results at the selected level.
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="VoxRelay 语音中转")
    parser.add_argument("--debug", action="store_true", help="显示请求和合成参数")
    parser.add_argument("--no-color", action="store_true", help="关闭日志着色")
    args = parser.parse_args()
    with make_server(
        "127.0.0.1", 1234, app, threaded=True, request_handler=RequestHandler
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            VoxRelay(app, debug=args.debug, color=not args.no_color).run()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
