"""The web page and the HTTP routes. The desktop app and the page use the same routes."""

from flask import Blueprint, current_app, jsonify, render_template, request

from .config import BED_HEIGHT, BED_WIDTH, PEN_DOWN_CMD, PEN_UP_CMD
from .gcode import analyze_gcode

bp = Blueprint("main", __name__)


def _grbl():
    return current_app.extensions["grbl"]


def _store():
    return current_app.extensions["store"]


def _json_body() -> dict:
    return request.get_json(silent=True) or {}


@bp.route("/")
def index():
    return render_template("index.html", bed_width=int(BED_WIDTH), bed_height=int(BED_HEIGHT))


@bp.route("/status")
def status():
    grbl, store = _grbl(), _store()
    return jsonify({
        "connected": grbl.connected,
        "port": grbl.port_name,
        "state": grbl.state,
        "mpos": grbl.mpos,
        "wpos": grbl.wpos,
        "streaming": grbl.streaming,
        "file": grbl.current_file,
        "selected": store.selected,
        "sent": grbl.sent_lines,
        "total": grbl.total_lines,
        "logs": list(grbl.logs),
    })


# --- Files ------------------------------------------------------------------


@bp.route("/files")
def list_files():
    store = _store()
    return jsonify({"files": store.list_files(), "selected": store.selected})


@bp.route("/select", methods=["POST"])
def select_file():
    store = _store()
    if not store.select(_json_body().get("filename", "")):
        return jsonify({"error": "File not found"}), 404
    return jsonify({"selected": store.selected})


@bp.route("/delete", methods=["POST"])
def delete_file():
    name = _store().delete(_json_body().get("filename", ""))
    if name:
        _grbl().log(f"Deleted: {name}")
    return jsonify({"ok": True})


@bp.route("/preview")
def preview():
    path = _store().path_of(request.args.get("filename", ""))
    if not path.is_file():
        return jsonify({"bounds": None, "segments": []})
    bounds, segments = analyze_gcode(path)
    return jsonify({"bounds": bounds, "segments": segments})


@bp.route("/upload", methods=["POST"])
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"message": "No file provided"}), 400
    dest = _store().save(f)
    _grbl().log(f"Uploaded: {dest.name}")
    return jsonify({"message": f"Uploaded {dest.name}", "filename": dest.name})


# --- Job --------------------------------------------------------------------


@bp.route("/start", methods=["POST"])
def start():
    path = _store().selected_path()
    if not path:
        return jsonify({"error": "Upload or select a file first"}), 400
    return jsonify({"started": _grbl().start_stream(path)})


@bp.route("/trace", methods=["POST"])
def trace():
    path = _store().selected_path()
    if not path:
        return jsonify({"error": "Upload or select a file first"}), 400
    return jsonify({"traced": _grbl().trace_bounds(path)})


@bp.route("/pause", methods=["POST"])
def pause():
    grbl = _grbl()
    grbl.paused = True
    grbl.send_realtime(b"!")
    return jsonify({"ok": True})


@bp.route("/resume", methods=["POST"])
def resume():
    grbl = _grbl()
    grbl.paused = False
    grbl.send_realtime(b"~")
    return jsonify({"ok": True})


@bp.route("/abort", methods=["POST"])
def abort():
    _grbl().emergency_abort()
    return jsonify({"ok": True})


# --- Pen and console --------------------------------------------------------


@bp.route("/pen/up", methods=["POST"])
def pen_up():
    _grbl().send_immediate(PEN_UP_CMD)
    return jsonify({"ok": True})


@bp.route("/pen/down", methods=["POST"])
def pen_down():
    _grbl().send_immediate(PEN_DOWN_CMD)
    return jsonify({"ok": True})


@bp.route("/pen/change", methods=["POST"])
def pen_change():
    data = _json_body()
    return jsonify({"ok": _grbl().pen_change(data.get("x"), data.get("y"))})


@bp.route("/pen/clean", methods=["POST"])
def pen_clean():
    data = _json_body()
    return jsonify({"ok": _grbl().pen_clean(data.get("x"), data.get("y"), data.get("size", 12.0))})


@bp.route("/cmd", methods=["POST"])
def send_cmd():
    cmd = _json_body().get("cmd", "")
    if cmd:
        _grbl().send_immediate(cmd)
    return jsonify({"ok": True})
