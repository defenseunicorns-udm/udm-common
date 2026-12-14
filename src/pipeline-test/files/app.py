"""Dependency-free API and initialization command for pipeline integration tests."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path


def load_configuration(path):
    configuration = json.loads(Path(path).read_text())
    if not isinstance(configuration, dict):
        raise ValueError("Configuration must be an object")
    if not isinstance(configuration.get("message"), str) or not configuration["message"].strip():
        raise ValueError("A non-empty message is required")
    if type(configuration.get("version")) is not int or configuration["version"] < 1:
        raise ValueError("A positive integer configuration version is required")
    return configuration


def create_server(configuration_path, host="0.0.0.0", port=8080):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/healthz":
                self.respond(200, {"status": "healthy"})
            elif self.path in ("/readyz", "/api/config"):
                try:
                    configuration = load_configuration(configuration_path)
                except (OSError, ValueError):
                    self.respond(503, {"status": "configuration-unavailable"})
                    return
                if self.path == "/readyz":
                    self.respond(200, {"status": "ready"})
                else:
                    self.respond(200, {"message": configuration["message"],
                                       "version": configuration["version"]})
            else:
                self.respond(404, {"status": "not-found"})

        def respond(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), Handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("initialize", "serve"))
    parser.add_argument("--config", default="/config/application.json")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if args.mode == "initialize":
        configuration = load_configuration(args.config)
        print(json.dumps({"status": "initialized", "version": configuration["version"]}))
        return
    with create_server(args.config, port=args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
