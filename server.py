import json
import subprocess
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
LOCK = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB), **kwargs)

    def send_json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path != "/api/latest-run":
            return super().do_GET()

        runs_folder = ROOT / "runs"
        completed = (
            list(runs_folder.glob("*/run.json"))
            if runs_folder.exists()
            else []
        )

        if not completed:
            self.send_json(404, {
                "error": "No completed runs found. Run an offline rehearsal first."
            })
            return

        latest = max(completed, key=lambda path: path.stat().st_mtime)
        run_folder = latest.parent

        try:
            transcript_files = sorted(
                (run_folder / "transcripts").glob("*.txt")
            )

            self.send_json(200, {
                "run_id": run_folder.name,
                "transcripts": [
                    {
                        "filename": path.name,
                        "text": path.read_text(encoding="utf-8")
                    }
                    for path in transcript_files
                ]
            })
        except Exception as error:
            self.send_json(500, {"error": str(error)})
            
    def do_POST(self):
        if self.path != "/api/mock-run":
            self.send_json(404, {"error": "Unknown endpoint"})
            return

        # Accept requests only from this local website.
        if self.headers.get("Origin") != "http://127.0.0.1:8000":
            self.send_json(403, {"error": "Open the local website URL."})
            return

        if self.headers.get("Content-Type") != "application/json":
            self.send_json(415, {"error": "Expected application/json"})
            return

        if not LOCK.acquire(blocking=False):
            self.send_json(409, {"error": "A rehearsal is already running."})
            return

        try:
            result = subprocess.run(
                [
                    sys.executable, "-m", "aven_sim",
                    "run", "suites/mock.yaml"
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=180
            )

            if result.returncode:
                self.send_json(500, {
                    "error": result.stderr or result.stdout
                })
                return

            self.send_json(200, {
                "message": "Offline rehearsal completed.",
                "output": result.stdout
            })

        except subprocess.TimeoutExpired:
            self.send_json(504, {
                "error": "Rehearsal timed out. Check the terminal and runs folder."
            })
        except Exception as error:
            self.send_json(500, {"error": str(error)})
        finally:
            LOCK.release()


if __name__ == "__main__":
    print("Open http://127.0.0.1:8000")
    print("Offline mock testing only. Press Control+C to stop.")
    ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()