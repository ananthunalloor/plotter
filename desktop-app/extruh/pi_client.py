"""HTTP calls to the Raspberry Pi server."""

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from .state import state


def _pi_request(req: urllib.request.Request, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:  # The server gives the reason in the body
        try:
            detail = json.loads(e.read().decode("utf-8"))
            reason = detail.get("error") or detail.get("message")
        except Exception:
            reason = None
        raise RuntimeError(reason or f"HTTP {e.code}") from e


def upload_to_pi_worker(filepath: str, base_url: str):
    path = Path(filepath)
    boundary = "----ExtruHStudioBoundary"
    try:
        file_bytes = path.read_bytes()
        body = (
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{path.name}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
            + file_bytes
            + f"\r\n--{boundary}--\r\n".encode("utf-8")
        )

        req = urllib.request.Request(
            base_url.rstrip("/") + "/upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        # A large file to a Pi Zero W over Wi-Fi can take much more than 5 s
        data = _pi_request(req, timeout=60)
        state.log(f"[Pi Server] {data.get('message', 'Upload OK')}")
    except Exception as e:
        state.log(f"[Pi Server ERROR] Upload of {path.name}: {e}")


def pi_post_worker(endpoint: str, payload: dict | None = None):
    try:
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers = {"Content-Type": "application/json"}
        else:
            data = b""
            headers = {}
        url = state.cfg.pi_server_url.rstrip("/") + endpoint
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        reply = _pi_request(req, timeout=5)
        # The server answers 200 also when it refuses, so read the answer
        if False in (reply.get("ok"), reply.get("started"), reply.get("traced")):
            state.log(
                f"[Pi Server ERROR] {endpoint} was refused. "
                "Check that the machine is connected and not busy."
            )
        else:
            state.log(f"[Pi Server] {endpoint}: OK")
    except Exception as e:
        state.log(f"[Pi Server ERROR] {endpoint}: {e}")


def pi_poll_loop():
    while True:
        if state.pi.poll_enabled:
            url = state.cfg.pi_server_url.rstrip("/") + "/status"
            try:
                with urllib.request.urlopen(url, timeout=1.2) as resp:
                    d = json.loads(resp.read().decode("utf-8"))
                    state.pi.connected = bool(d.get("connected", False))
                    state.pi.machine_state = str(d.get("state", "Unknown"))
                    wpos = d.get("wpos", [0.0, 0.0])
                    state.pi.wpos = (float(wpos[0]), float(wpos[1]))
                    state.pi.sent = int(d.get("sent", 0))
                    state.pi.total = int(d.get("total", 0))
                    state.pi.paused = bool(d.get("paused", False))
                    state.pi.alarm = str(d.get("alarm") or "")
                    eta = d.get("eta_s")  # Older servers do not send this
                    state.pi.eta_s = int(eta) if eta is not None else None
            except Exception:
                state.pi.connected = False
                state.pi.machine_state = "Unreachable"
                state.pi.alarm = ""
                state.pi.eta_s = None
        time.sleep(0.5)
