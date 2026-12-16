"""ExtruH A3 pen plotter: the Flask server for the Pi Zero W."""

from pathlib import Path

from flask import Flask

from .grbl import GrblController
from .jobs import UploadStore
from .routes import bp


def create_app(grbl: GrblController | None = None, store: UploadStore | None = None) -> Flask:
    """Make the web app.

    Without arguments, the app makes its own controller and starts it.
    A test can give a controller. The test then starts it, or not.
    """
    app = Flask(__name__)
    app.extensions["store"] = store or UploadStore()
    if grbl is None:
        grbl = GrblController()
        grbl.start()
    app.extensions["grbl"] = grbl

    static = Path(app.static_folder)

    @app.context_processor
    def asset_helpers():
        def asset(filename: str) -> str:
            """A static file URL. The file time in the URL makes the browser load a new file."""
            try:
                version = int((static / filename).stat().st_mtime)
            except OSError:
                version = 0
            return f"/static/{filename}?v={version}"

        return {"asset": asset}

    app.register_blueprint(bp)
    return app
