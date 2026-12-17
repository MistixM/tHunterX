"""CRM API emulator: accepts leads over HTTP and forwards them to Telegram."""
import hmac
import json
import logging
import math
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from config import ConfigError, load_config
from storage import Storage
from telegram import Telegram, TelegramError, format_lead
from validation import validate

LEADS_PATH = "/api/leads"
MAX_BODY = 64 * 1024

log = logging.getLogger("crm-api")


class LeadHandler(BaseHTTPRequestHandler):
    timeout = 15  # seconds to wait for a slow client
    server_version = "crm-api"
    sys_version = ""

    def do_POST(self):
        try:
            self._reply(*self._handle_lead())
        except (TimeoutError, ConnectionError):
            self.close_connection = True
        except Exception:
            log.exception("unexpected error")
            self._reply(500, {"error": "internal_error"})

    def _handle_lead(self):
        if self._path() != LEADS_PATH:
            return 404, {"error": "not_found"}

        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            return 400, {"error": "invalid_data", "fields": {"body": "Content-Length is required"}}
        if len(length) > 10 or int(length) > MAX_BODY:
            return 413, {"error": "body_too_large"}
        body = self.rfile.read(int(length))

        key = self.headers.get("X-API-Key", "")
        if not hmac.compare_digest(key.encode(), self.server.config.api_key.encode()):
            return 401, {"error": "invalid_api_key"}

        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return 400, {"error": "invalid_data", "fields": {"body": "must be valid JSON"}}
        lead, errors = validate(data)
        if errors:
            return 400, {"error": "invalid_data", "fields": errors}

        storage = self.server.storage
        lead_id = storage.reserve(lead)
        if lead_id is None:
            return 409, {"error": "duplicate"}
        try:
            self.server.telegram.send(format_lead(lead_id, lead))
        except TelegramError as error:
            storage.release(lead_id)
            log.error("Telegram failed: %s", error)
            headers = {}
            if error.retry_after:
                headers["Retry-After"] = str(math.ceil(error.retry_after))
            return 502, {"error": "telegram_unavailable"}, headers
        except BaseException:
            storage.release(lead_id)
            raise
        storage.confirm(lead_id)
        return 201, {"status": "accepted", "id": lead_id}

    def _other_method(self):
        if self._path() == LEADS_PATH:
            self._reply(405, {"error": "method_not_allowed"}, {"Allow": "POST"})
        else:
            self._reply(404, {"error": "not_found"})

    do_GET = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _other_method

    def _path(self):
        return self.path.split("?", 1)[0]

    def _reply(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format, *args):
        log.info("%s %s", self.client_address[0], format % args)


def create_server(config):
    server = ThreadingHTTPServer((config.host, config.port), LeadHandler)
    server.config = config
    server.storage = Storage(config.db_path)
    server.telegram = Telegram(
        config.bot_token, config.chat_id, config.telegram_api_base, config.telegram_rate_per_minute
    )
    return server


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config(Path(__file__).with_name(".env"))
    except ConfigError as error:
        sys.exit(f"Configuration error: {error}")
    server = create_server(config)
    log.info("Listening on http://%s:%s%s", config.host, server.server_port, LEADS_PATH)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Stopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
