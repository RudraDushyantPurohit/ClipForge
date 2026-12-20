"""Local review dashboard for a rendered video and its upload details."""

import os
import threading
import webbrowser

from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.serving import make_server

import config
from agents.publish_metadata import market_expired
from publishing import require_youtube_setup, upload_request
from uploader.router import UploadRejected


app = Flask(__name__, template_folder="templates")
_state = {"review_data": {}, "decision": None, "approved_request": None, "refresh": None}


@app.route("/")
def index():
    return render_template("review.html")


@app.route("/api/data")
def get_data():
    safe = {k: v for k, v in _state["review_data"].items() if k not in ("video_path", "thumbnail_path")}
    return jsonify({**safe, "channel_id": config.BUFFER_CHANNEL_ID if config.YOUTUBE_UPLOAD_PROVIDER == "buffer" else config.YOUTUBE_CHANNEL_ID,
                    "provider": config.YOUTUBE_UPLOAD_PROVIDER, "can_refresh": _state["refresh"] is not None,
                    "has_thumbnail": bool(_thumbnail_path())})


@app.route("/video")
def serve_video():
    path = _state["review_data"].get("video_path", "")
    if path and os.path.exists(path):
        return send_file(path, mimetype="video/mp4")
    abort(404)


def _thumbnail_path():
    path = _state["review_data"].get("thumbnail_path")
    if path and path.suffix.lower() in (".jpg", ".jpeg", ".png") and path.is_file():
        return path.resolve()
    return None


@app.route("/thumbnail")
def serve_thumbnail():
    path = _thumbnail_path()
    return send_file(path) if path else abort(404)


@app.route("/api/approve", methods=["POST"])
def approve():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Send the edited YouTube details."), 400
    data = _state["review_data"]
    try:
        require_youtube_setup()
        if market_expired(data["upload"].get("market_published_at")):
            raise UploadRejected("The market coverage expired. Refresh the YouTube details before approving.")
        _state["approved_request"] = upload_request(data["video_path"], {**data["upload"], **body},
                                                     is_short=data["is_short"],
                                                     thumbnail_path=data.get("thumbnail_path"))
    except UploadRejected as error:
        return jsonify(error=str(error)), 400
    _state["decision"] = "approved"
    return jsonify(status="approved")


@app.route("/api/reject", methods=["POST"])
def reject():
    _state["decision"] = "rejected"
    return jsonify(status="rejected")


@app.route("/api/refresh", methods=["POST"])
def refresh():
    if _state["refresh"] is None:
        return jsonify(error="Market refresh is available for Shorts."), 400
    try:
        _state["review_data"]["upload"] = _state["refresh"]()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return get_data()


def start_review_server(review_data, refresh_metadata=None):
    """Return the approved upload request after the local review ends."""
    _state.update(review_data=review_data, decision=None, approved_request=None, refresh=refresh_metadata)
    with make_server("127.0.0.1", config.REVIEW_PORT, app) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        print(f"   Review dashboard at {url}")
        while _state["decision"] is None:
            server.handle_request()
    return _state["approved_request"]
