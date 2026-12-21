import logging
from typing import cast

from flask import Flask
from flask.json.provider import DefaultJSONProvider

from speech.routes.openai_compat import openai_compat
from speech.rules import DEFAULT

app = Flask(__name__)
app.config["RULESET"] = DEFAULT
cast(DefaultJSONProvider, app.json).ensure_ascii = False
app.logger.setLevel(logging.INFO)
app.register_blueprint(openai_compat)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=1234, debug=False)
