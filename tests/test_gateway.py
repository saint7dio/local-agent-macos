import io
import json
import unittest
from unittest.mock import patch, MagicMock
from gateway import Handler


def handler(path, body=None, host="127.0.0.1:11436", origin=None):
    obj = Handler.__new__(Handler)
    obj.command = "POST"
    obj.path = path
    raw = json.dumps(body or {}).encode()
    obj.headers = {"Host": host, "Content-Length": str(len(raw))}
    if origin:
        obj.headers["Origin"] = origin
    obj.rfile = io.BytesIO(raw)
    obj.wfile = io.BytesIO()
    obj.send_response = MagicMock()
    obj.send_header = MagicMock()
    obj.end_headers = MagicMock()
    return obj


class GatewayTests(unittest.TestCase):
    @patch("gateway.http.client.HTTPConnection")
    def test_administration_never_reaches_ollama(self, connection):
        for path in ["/api/pull", "/api/create", "/api/delete", "/api/copy", "/api/push"]:
            request = handler(path)
            request.forward()
            request.send_response.assert_called_with(403)
        connection.assert_not_called()

    @patch("gateway.http.client.HTTPConnection")
    def test_foreign_hosts_and_browser_origins_rejected(self, connection):
        for request in [handler("/api/chat", host="attacker.example:11436"),
                        handler("/api/chat", origin="https://attacker.example")]:
            request.forward()
            request.send_response.assert_called_with(403)
        connection.assert_not_called()

    @patch("gateway.http.client.HTTPConnection")
    def test_unapproved_models_rejected(self, connection):
        request = handler("/api/chat", {"model": "cloud-model"})
        request.forward()
        request.send_response.assert_called_with(403)
        connection.assert_not_called()

    @patch("gateway.http.client.HTTPConnection")
    def test_context_output_and_keepalive_cannot_be_expanded(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "application/json"
        response.read1.side_effect = [b'{}', b'']
        request = handler("/api/chat", {"model": "qwen2.5-coder:7b-instruct-q4_K_M",
                          "options": {"num_ctx": 999999, "num_predict": -1}, "keep_alive": -1})
        request.forward()
        sent = json.loads(connection.return_value.request.call_args.args[2])
        self.assertEqual(sent["options"]["num_ctx"], 4096)
        self.assertEqual(sent["options"]["num_predict"], 1024)
        self.assertEqual(sent["keep_alive"], "2m")


if __name__ == "__main__":
    unittest.main()
