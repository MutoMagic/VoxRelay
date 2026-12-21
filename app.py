import logging
from pathlib import Path
from typing import cast

from flask import Flask
from flask.json.provider import DefaultJSONProvider

from speech.config import ConfigStore
from speech.routes.openai_compat import openai_compat

app = Flask(__name__)
app.config["CONFIG_STORE"] = ConfigStore(Path("voxrelay.toml"), app.logger)
cast(DefaultJSONProvider, app.json).ensure_ascii = False
app.logger.setLevel(logging.INFO)
app.register_blueprint(openai_compat)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=1234, debug=False)
