"""Telegram Bot API uchun kichik o'ram."""
import re

import requests

TG_LIMIT = 4096


class TelegramError(RuntimeError):
    pass


class Telegram:
    def __init__(self, token: str, session=None):
        self._base = f"https://api.telegram.org/bot{token}/"
        self._http = session or requests.Session()

    def call(self, method: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        resp = self._http.post(self._base + method, json=params, timeout=60)
        try:
            data = resp.json()
        except ValueError:
            # Tokenni logga chiqarmaslik uchun faqat metod nomi va status yoziladi.
            raise TelegramError(f"{method}: HTTP {resp.status_code}")
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'nomaʼlum xato')}")
        return data["result"]

    def send_html(self, chat_id, html: str, reply_markup=None):
        """HTML formatda yuboradi; formatlash xato bo'lsa oddiy matn sifatida yuboradi."""
        if len(html) <= TG_LIMIT:
            try:
                return self.call("sendMessage", chat_id=chat_id, text=html, parse_mode="HTML",
                                 reply_markup=reply_markup, link_preview_options={"is_disabled": True})
            except TelegramError as e:
                if "parse" not in str(e).lower():
                    raise
        return self.call("sendMessage", chat_id=chat_id, text=strip_html(html)[:TG_LIMIT],
                         reply_markup=reply_markup, link_preview_options={"is_disabled": True})

    def edit_html(self, chat_id, message_id, html: str, reply_markup=None):
        if len(html) <= TG_LIMIT:
            try:
                return self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=html,
                                 parse_mode="HTML", reply_markup=reply_markup,
                                 link_preview_options={"is_disabled": True})
            except TelegramError as e:
                if "parse" not in str(e).lower():
                    raise
        return self.call("editMessageText", chat_id=chat_id, message_id=message_id,
                         text=strip_html(html)[:TG_LIMIT], reply_markup=reply_markup,
                         link_preview_options={"is_disabled": True})


def strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", "", html)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&")
