import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, send_from_directory

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 4096

run_lock = threading.Lock()
last_started = 0.0


@app.get("/")
def homepage():
    return send_from_directory(WEB, "index.html")


@app.get("/<path:filename>")
def website_file(filename):
    # Serve website assets only—not harness source or run files.
    return send_from_directory(WEB, filename)


@app.get("/api/health")
def health():
    return jsonify(status="ok", mode="mock")


@app.post("/api/mock-run")
def mock_run():
    global last_started

    # Only accept requests sent from this website.
    origin = urlsplit(request.headers.get("Origin", ""))
    if (
        origin.scheme not in ("http", "https")
        or origin.netloc != request.host
    ):
        return jsonify(error="Open the website on its hosted address."), 403

    if not request.is_json:
        return jsonify(error="Expected a JSON request."), 415

    if not run_lock.acquire(blocking=False):
        return jsonify(error="A rehearsal is already running. Try again shortly."), 409

    try:
        if time.monotonic() - last_started < 30:
            return jsonify(
                error="Please wait 30 seconds between rehearsals."
            ), 429

        last_started = time.monotonic()

        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "aven_sim",
                "run",
                "suites/mock.yaml",
                "--mock"
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=180
        )

        if result.returncode != 0:
            app.logger.error(
                "Mock rehearsal failed:\n%s\n%s",
                result.stdout,
                result.stderr
            )
            return jsonify(
                error="The rehearsal failed. Check the Render logs."
            ), 500

        return jsonify(
            message="Offline rehearsal completed.",
            output=result.stdout
        )

    except subprocess.TimeoutExpired:
        return jsonify(
            error="The rehearsal timed out. Please try again later."
        ), 504

    except Exception:
        app.logger.exception("Could not start mock rehearsal")
        return jsonify(
            error="Could not start the rehearsal. Check the server logs."
        ), 500

    finally:
        run_lock.release()


@app.get("/api/latest-run")
def latest_run():
    runs_folder = ROOT / "runs"
    completed = (
        list(runs_folder.glob("*/run.json"))
        if runs_folder.exists()
        else []
    )

    if not completed:
        return jsonify(
            error="No saved runs found. Run a rehearsal first."
        ), 404

    latest = max(completed, key=lambda path: path.stat().st_mtime)
    run_folder = latest.parent

    try:
        files = sorted((run_folder / "transcripts").glob("*.txt"))

        return jsonify(
            run_id=run_folder.name,
            transcripts=[
                {
                    "filename": path.name,
                    "text": path.read_text(encoding="utf-8")
                }
                for path in files
            ]
        )

    except Exception:
        app.logger.exception("Could not load saved results")
        return jsonify(error="Could not load saved results."), 500


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8000")),
        debug=False
    )