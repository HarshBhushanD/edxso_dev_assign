"""Minimal webhook receiver so Alertmanager notifications are delivered to a real listener."""

import json
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer


class AlertHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw}

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": "alert-logger",
            "path": self.path,
            "status": payload.get("status", "unknown"),
            "alerts": [
                {
                    "alertname": a.get("labels", {}).get("alertname"),
                    "severity": a.get("labels", {}).get("severity"),
                    "state": a.get("status"),
                    "summary": a.get("annotations", {}).get("summary"),
                }
                for a in payload.get("alerts", [])
            ],
        }
        sys.stdout.write(json.dumps(record) + "\n")
        sys.stdout.flush()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"received":true}')

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9099), AlertHandler).serve_forever()
