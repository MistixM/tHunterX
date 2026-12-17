"""Sending a lead through the public Telegram Bot API."""
import json
import urllib.error
import urllib.request
from http.client import HTTPException

from ratelimit import RateLimited, RateLimiter

TIMEOUT = 10


class TelegramError(Exception):
    """The message is safe to log: it never contains the request URL (it holds the token)."""

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(error):
    """Seconds to pause, from the body of an HTTP 429 response."""
    try:
        return max(1, int(json.load(error)["parameters"]["retry_after"]))
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        return 5


def format_lead(lead_id, lead):
    return "\n".join([
        f"Нова заявка №{lead_id}",
        "",
        f"Ім'я: {lead['name']}",
        f"Телефон: {lead['phone']}",
        f"Email: {lead['email']}",
        f"Країна: {lead['country']}",
        f"Товар: {lead['product']}",
        f"Кількість: {lead['quantity']}",
        f"Коментар: {lead['comment'] or '-'}",
    ])


class Telegram:
    def __init__(self, token, chat_id, api_base, per_minute):
        self._url = f"{api_base}/bot{token}/sendMessage"
        self._chat_id = chat_id
        self.limiter = RateLimiter(per_minute)

    def send(self, text):
        try:
            self.limiter.wait()
            if not self._post(text):
                self.limiter.wait()  # pauses as long as Telegram asked
                if not self._post(text):
                    raise TelegramError("HTTP 429")
        except RateLimited as error:
            raise TelegramError(str(error), error.retry_after) from None

    def _post(self, text):
        """Send one message. Return False if Telegram answered 429."""
        # No parse_mode: customer text is shown as is and cannot inject markup.
        body = json.dumps({"chat_id": self._chat_id, "text": text}).encode()
        try:
            request = urllib.request.Request(
                self._url, data=body, headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                result = json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                if error.code == 429:
                    self.limiter.block(_retry_after(error))
                    return False
                raise TelegramError(f"HTTP {error.code}") from None
        except (OSError, HTTPException, ValueError) as error:
            raise TelegramError(type(error).__name__) from None
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramError("unexpected response")
        return True
