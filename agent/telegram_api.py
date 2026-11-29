"""Telegram Bot API uchun kichik o'ram."""
import json
import re

import requests

TG_LIMIT = 4096
CAPTION_LIMIT = 1024


class TelegramError(RuntimeError):
    pass


def _result(method: str, resp):
    try:
        data = resp.json()
    except ValueError:
        # Tokenni logga chiqarmaslik uchun faqat metod nomi va status yoziladi.
        raise TelegramError(f"{method}: HTTP {resp.status_code}")
    if not data.get("ok"):
        raise TelegramError(f"{method}: {data.get('description', 'nomaʼlum xato')}")
    return data["result"]


def _reply(reply_to):
    return {"message_id": reply_to, "allow_sending_without_reply": True} if reply_to else None


class Telegram:
    def __init__(self, token: str, session=None):
        self._base = f"https://api.telegram.org/bot{token}/"
        self._file_base = f"https://api.telegram.org/file/bot{token}/"
        self._http = session or requests.Session()

    def call(self, method: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        return _result(method, self._http.post(self._base + method, json=params, timeout=60))

    def download(self, file_id: str, max_bytes: int = 5_000_000) -> bytes:
        """Telegram'dagi faylni (masalan, izohdagi rasmni) yuklab oladi."""
        info = self.call("getFile", file_id=file_id)
        if int(info.get("file_size") or 0) > max_bytes:
            raise TelegramError("getFile: fayl juda katta")
        resp = self._http.get(self._file_base + info["file_path"], timeout=60)
        if resp.status_code != 200:
            raise TelegramError(f"getFile: HTTP {resp.status_code}")
        return resp.content

    def call_files(self, method: str, files: dict, **params):
        """Fayl yuklash (multipart). Murakkab maydonlar JSON qilib yuboriladi."""
        data = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list, bool)) else str(v))
                for k, v in params.items() if v is not None}
        return _result(method, self._http.post(self._base + method, data=data, files=files, timeout=120))

    def send_html(self, chat_id, html: str, reply_markup=None, reply_to=None):
        """HTML formatda yuboradi; formatlash xato bo'lsa oddiy matn sifatida yuboradi."""
        common = dict(reply_markup=reply_markup, reply_parameters=_reply(reply_to),
                      link_preview_options={"is_disabled": True})
        if len(html) <= TG_LIMIT:
            try:
                return self.call("sendMessage", chat_id=chat_id, text=html, parse_mode="HTML", **common)
            except TelegramError as e:
                if "parse" not in str(e).lower():
                    raise
        return self.call("sendMessage", chat_id=chat_id, text=strip_html(html)[:TG_LIMIT], **common)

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

    def send_photo(self, chat_id, png: bytes, caption: str | None = None, reply_markup=None, reply_to=None,
                   html: bool = True):
        """PNG rasmni izoh bilan yuboradi; HTML xato bo'lsa izohni oddiy matn qiladi."""
        common = dict(reply_markup=reply_markup, reply_parameters=_reply(reply_to))
        files = {"photo": ("rasm.png", png, "image/png")}
        if caption and html:
            try:
                return self.call_files("sendPhoto", files, chat_id=chat_id, caption=caption,
                                       parse_mode="HTML", **common)
            except TelegramError as e:
                if "parse" not in str(e).lower():
                    raise
            caption = strip_html(caption)
        return self.call_files("sendPhoto", files, chat_id=chat_id,
                               caption=caption[:CAPTION_LIMIT] if caption else None, **common)


def strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", "", html)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&")


def visible_len(html: str) -> int:
    """Telegram hisoblaydigan uzunlik (teglarsiz)."""
    return len(strip_html(html))
