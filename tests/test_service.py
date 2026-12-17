"""End-to-end tests against a fake local Telegram server."""
import http.client
import json
import logging
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import ConfigError, load_config  # noqa: E402
from server import create_server  # noqa: E402

LEAD = {
    "name": "Inês Carvalho Matos",
    "phone": "+351 936 218 407",
    "email": "ines@example.com",
    "country": "PT",
    "product": "Marta corner sofa, grey velvet",
    "quantity": 1,
    "comment": "4th floor <b>without</b> a lift",
}
TOKEN = "111:secret"


class FakeTelegram(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        time.sleep(self.server.delay)
        self.server.messages.append((self.path, body))
        status = self.server.statuses.pop(0) if self.server.statuses else self.server.status
        answer = {"ok": status == 200}
        if status == 429:
            answer["parameters"] = {"retry_after": self.server.retry_after}
        payload = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def start(server):
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    return server


def stop(server):
    server.shutdown()
    server.server_close()


class ServiceTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = Path(tmp.name) / ".env"

        self.telegram = ThreadingHTTPServer(("127.0.0.1", 0), FakeTelegram)
        self.telegram.messages, self.telegram.status, self.telegram.delay = [], 200, 0
        self.telegram.statuses, self.telegram.retry_after = [], 1
        start(self.telegram)
        self.addCleanup(lambda: stop(self.telegram))

        self.start_service(f"http://127.0.0.1:{self.telegram.server_port}")
        self.addCleanup(lambda: stop(self.service))

    def start_service(self, api_base):
        self.env.write_text(
            f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_CHAT_ID=42\nAPI_KEY='key'\nPORT=0\n"
            f"TELEGRAM_API_BASE={api_base}\n"
        )
        self.service = start(create_server(load_config(self.env)))
        self.service.telegram.limiter.min_interval = 0  # keep tests fast

    def request(self, body, key="key", method="POST", path="/api/leads"):
        connection = http.client.HTTPConnection("127.0.0.1", self.service.server_port, timeout=5)
        try:
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            connection.request(method, path, raw, {"X-API-Key": key} if key else {})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_201_sends_message(self):
        status, body = self.request(LEAD)
        self.assertEqual((status, body["status"]), (201, "accepted"))
        [(path, message)] = self.telegram.messages
        self.assertEqual(path, f"/bot{TOKEN}/sendMessage")
        self.assertEqual(message["chat_id"], "42")
        for text in ("Inês", "+351936218407", "ines@example.com", "PT", "Marta", "<b>without</b>"):
            self.assertIn(text, message["text"])

    def test_comment_is_optional(self):
        self.assertEqual(self.request({k: v for k, v in LEAD.items() if k != "comment"})[0], 201)

    def test_400_reports_every_bad_field(self):
        status, body = self.request({"comment": 5})
        self.assertEqual(status, 400)
        self.assertEqual(set(body["fields"]), {*LEAD})

    def test_400_bad_values(self):
        cases = [
            ("email", "valentina.rojas.cl@gmail"), ("email", "a b@example.com"),
            ("phone", "936218407"), ("phone", "+35193621840x"), ("country", "Portugal"),
            ("quantity", 0), ("quantity", "1"), ("quantity", True), ("quantity", 1.5),
            ("name", "   "), ("name", "x" * 101), ("name", "\ud800"), ("comment", "\x00"),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                status, body = self.request({**LEAD, field: value})
                self.assertEqual((status, list(body["fields"])), (400, [field]))
        self.assertEqual(self.telegram.messages, [])

    def test_400_bad_json(self):
        for raw in (b"", b"{", b"[]", b"\xff", b"[" * 60000):
            with self.subTest(raw=raw[:5]):
                self.assertEqual(self.request(raw)[0], 400)

    def test_401_comes_before_validation(self):
        for key in (None, "wrong", "\xe9"):
            with self.subTest(key=key):
                self.assertEqual(self.request({}, key=key)[0], 401)

    def test_409_ignores_formatting(self):
        self.assertEqual(self.request(LEAD)[0], 201)
        same = {**LEAD, "phone": "+351-936-218-407", "email": "INES@example.com", "comment": ""}
        self.assertEqual(self.request(same)[0], 409)
        self.assertEqual(self.request({**LEAD, "product": "Another sofa"})[0], 201)
        self.assertEqual(len(self.telegram.messages), 2)

    def test_409_after_restart(self):
        self.assertEqual(self.request(LEAD)[0], 201)
        stop(self.service)
        self.start_service(f"http://127.0.0.1:{self.telegram.server_port}")
        self.assertEqual(self.request(LEAD)[0], 409)

    def test_simultaneous_duplicates_send_once(self):
        self.telegram.delay = 0.2
        with ThreadPoolExecutor(8) as pool:
            statuses = sorted(s for s, _ in pool.map(self.request, [LEAD] * 8))
        self.assertEqual(statuses, [201] + [409] * 7)
        self.assertEqual(len(self.telegram.messages), 1)

    def test_502_then_retry_succeeds(self):
        for bad_status in (401, 500):
            self.telegram.status = bad_status
            self.assertEqual(self.request(LEAD)[0], 502)
        self.telegram.status = 200
        self.assertEqual(self.request(LEAD)[0], 201)

    def test_502_when_unreachable_does_not_log_token(self):
        stop(self.service)
        self.start_service("http://127.0.0.1:1")
        logging.disable(logging.NOTSET)
        with self.assertLogs("crm-api") as logs:
            self.assertEqual(self.request(LEAD)[0], 502)
        self.assertNotIn("secret", "\n".join(logs.output))

    def test_unfinished_reservation_is_cleared_on_restart(self):
        self.service.storage.reserve({**LEAD, "phone": "+351936218407"})
        self.assertEqual(self.request(LEAD)[0], 409)
        stop(self.service)
        self.start_service(f"http://127.0.0.1:{self.telegram.server_port}")
        self.assertEqual(self.request(LEAD)[0], 201)

    def test_messages_are_spaced(self):
        self.service.telegram.limiter.min_interval = 0.3
        leads = [{**LEAD, "product": f"Sofa {n}"} for n in range(3)]
        started = time.monotonic()
        with ThreadPoolExecutor(3) as pool:
            self.assertEqual([s for s, _ in pool.map(self.request, leads)], [201] * 3)
        self.assertGreaterEqual(time.monotonic() - started, 0.6)

    def test_502_over_minute_limit_then_retry(self):
        for n in range(20):
            self.assertEqual(self.request({**LEAD, "product": f"Sofa {n}"})[0], 201)
        self.assertEqual(self.request(LEAD)[0], 502)
        self.assertEqual(len(self.telegram.messages), 20)
        self.service.telegram.limiter._slots.clear()  # as if a minute has passed
        self.assertEqual(self.request(LEAD)[0], 201)

    def test_telegram_429_is_retried_after_pause(self):
        self.telegram.statuses = [429]
        started = time.monotonic()
        self.assertEqual(self.request(LEAD)[0], 201)
        self.assertGreaterEqual(time.monotonic() - started, 1)

    def test_long_telegram_429_gives_502_with_retry_after(self):
        self.telegram.statuses, self.telegram.retry_after = [429], 30
        connection = http.client.HTTPConnection("127.0.0.1", self.service.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("POST", "/api/leads", json.dumps(LEAD).encode(), {"X-API-Key": "key"})
        response = connection.getresponse()
        self.assertEqual((response.status, response.getheader("Retry-After")), (502, "30"))

    def test_other_http_errors(self):
        self.assertEqual(self.request(LEAD, path="/nope")[0], 404)
        self.assertEqual(self.request(b"", method="GET")[0], 405)
        self.assertEqual(self.request(b"x" * (64 * 1024 + 1))[0], 413)

    def test_missing_settings(self):
        self.env.write_text("PORT=8080\n")
        with self.assertRaisesRegex(ConfigError, "API_KEY"):
            load_config(self.env)


if __name__ == "__main__":
    unittest.main()
