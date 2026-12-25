"""The web page and the HTTP routes. The desktop app and the page use the same routes."""

from flask import Blueprint, current_app, jsonify, render_template, request

from .config import BED_HEIGHT, BED_TOLERANCE, BED_WIDTH, PEN_DOWN_CMD, PEN_UP_CMD
from .gcode import analyze_gcode, check_bed, read_idle_release, read_speed_options
from .jobs import UploadError

bp = Blueprint("main", __name__)


def _grbl():
    return current_app.extensions["grbl"]


def _store():
    return current_app.extensions["store"]


def _json_body() -> dict:
    return request.get_json(silent=True) or {}


@bp.route("/")
def index():
    return render_template(
        "index.html", bed_width=int(BED_WIDTH), bed_height=int(BED_HEIGHT)
    )


@bp.route("/status")
def status():
    grbl, store = _grbl(), _store()
    return jsonify(
        {
            "connected": grbl.connected,
            "port": grbl.port_name,
            "board": grbl.board,
            "state": grbl.state,
            "mpos": grbl.mpos,
            "wpos": grbl.wpos,
            "streaming": grbl.streaming,
            "file": grbl.current_file,
            "selected": store.selected,
            "sent": grbl.sent_lines,
            "total": grbl.total_lines,
            "paused": grbl.paused,
            "alarm": grbl.last_alarm,
            "eta_s": grbl.eta_seconds(),
            "speed": grbl.draw_speed,
            "limit": grbl.max_feed,
            "motors": "off" if grbl.sleeping else "on",
            "position_lost": grbl.position_lost,
            "idle_release_s": grbl.idle_release_s,
            "logs": list(grbl.logs),
        }
    )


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
    try:
        dest = _store().save(f)
    except UploadError as e:
        return jsonify({"error": str(e)}), 400
    _grbl().log(f"Uploaded: {dest.name}")
    return jsonify({"message": f"Uploaded {dest.name}", "filename": dest.name})


# --- Job --------------------------------------------------------------------


def _position_error():
    """A 409 answer if the motors were released and the position is not known again."""
    if not _grbl().position_lost:
        return None
    return jsonify(
        {
            "error": "The motors were released, so the position is lost. "
            "Click Home ($H), or Unlock ($X) and Set Origin. Then try again."
        }
    ), 409


def _bed_error(path) -> str | None:
    """A message if the file leaves the bed. Soft limits are off, so the server checks it."""
    message = check_bed(path, BED_WIDTH, BED_HEIGHT, BED_TOLERANCE)
    if message:
        _grbl().log(f"[WARN] {path.name}: {message}")
    return message


@bp.route("/start", methods=["POST"])
def start():
    path = _store().selected_path()
    if not path:
        return jsonify({"error": "Upload or select a file first"}), 400
    if refused := _position_error():
        return refused
    body = _json_body()
    # A client can send {"speed": 80, "limit": 3000}: the draw speed in percent of the
    # speed in the file, and the highest feed in mm/min (0 = no limit).
    try:
        speed, limit = read_speed_options(body)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    # A client can send {"force": true} to start a file that leaves the bed.
    message = None if body.get("force") else _bed_error(path)
    if message:
        return jsonify({"error": message}), 400
    return jsonify({"started": _grbl().start_stream(path, speed, limit)})


@bp.route("/trace", methods=["POST"])
def trace():
    path = _store().selected_path()
    if not path:
        return jsonify({"error": "Upload or select a file first"}), 400
    if refused := _position_error():
        return refused
    message = _bed_error(path)
    if message:
        return jsonify({"error": message}), 400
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


# --- Motors -----------------------------------------------------------------


@bp.route("/release", methods=["POST"])
def release():
    """Lift the pen and release the motors, so a person can move the carriage by hand."""
    done, message = _grbl().release_motors()
    if not done:
        return jsonify({"error": message}), 409
    return jsonify({"ok": True, "message": message})


@bp.route("/release/auto", methods=["POST"])
def release_auto():
    """Set the idle time before the motors release. {"seconds": 300}. 0 = never."""
    try:
        seconds = read_idle_release(_json_body())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    _grbl().set_idle_release(seconds)
    return jsonify({"ok": True, "seconds": seconds})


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
    if refused := _position_error():
        return refused
    data = _json_body()
    return jsonify({"ok": _grbl().pen_change(data.get("x"), data.get("y"))})


@bp.route("/pen/clean", methods=["POST"])
def pen_clean():
    if refused := _position_error():
        return refused
    data = _json_body()
    return jsonify(
        {"ok": _grbl().pen_clean(data.get("x"), data.get("y"), data.get("size", 12.0))}
    )


@bp.route("/cmd", methods=["POST"])
def send_cmd():
    cmd = _json_body().get("cmd", "")
    if cmd:
        _grbl().send_immediate(cmd)
    return jsonify({"ok": True})
