#!/usr/bin/env python3
"""Exercise the same API and initialization command shipped in the Helm chart."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen


APP_PATH = Path(__file__).resolve().parents[1] / "src/pipeline-test/files/app.py"
SPEC = importlib.util.spec_from_file_location("pipeline_app", APP_PATH)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)


class PipelineApplicationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="udm-api-")
        self.addCleanup(self.directory.cleanup)
        self.configuration_path = Path(self.directory.name) / "application.json"
        self.write_configuration({"message": "configured test message", "version": 1})

    def write_configuration(self, configuration):
        self.configuration_path.write_text(json.dumps(configuration))

    def initialize(self):
        return subprocess.run(
            [sys.executable, "-B", str(APP_PATH), "initialize", "--config", str(self.configuration_path)],
            capture_output=True, text=True,
        )

    def test_initialization_command(self):
        result = self.initialize()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"status": "initialized", "version": 1})

    def test_initialization_rejects_invalid_configuration(self):
        for invalid in ({}, {"message": "", "version": 1}, {"message": "test", "version": True}, []):
            with self.subTest(invalid=invalid):
                self.write_configuration(invalid)
                self.assertNotEqual(self.initialize().returncode, 0)
        self.configuration_path.unlink()
        self.assertNotEqual(self.initialize().returncode, 0)

    def test_http_api_and_configuration_changes(self):
        server = APP.create_server(self.configuration_path, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def get(path):
                url = f"http://127.0.0.1:{server.server_port}{path}"
                try:
                    response = urlopen(url, timeout=5)
                except HTTPError as error:
                    response = error
                with response:
                    return response.status, json.load(response)

            self.assertEqual(get("/healthz"), (200, {"status": "healthy"}))
            self.assertEqual(get("/readyz"), (200, {"status": "ready"}))
            self.assertEqual(get("/api/config"), (200, {"message": "configured test message", "version": 1}))
            self.assertEqual(get("/missing")[0], 404)
            self.write_configuration({"message": "updated", "version": 2})
            self.assertEqual(get("/api/config"), (200, {"message": "updated", "version": 2}))
            self.configuration_path.write_text("invalid JSON")
            self.assertEqual(get("/readyz")[0], 503)
            self.assertEqual(get("/api/config")[0], 503)
            self.assertEqual(get("/healthz")[0], 200)
            self.configuration_path.unlink()
            self.assertEqual(get("/readyz")[0], 503)
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
