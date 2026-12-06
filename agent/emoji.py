"""Premium (custom) emoji: egasining to'plami va matnga qo'llash.

Bot API 9.4 dan boshlab bot egasida Telegram Premium bo'lsa, bot shaxsiy chat, guruh va superguruhlarga
premium emoji yubora oladi. Kanallarda hozircha ruxsat yo'q: u yerda Telegram rad etsa, matn oddiy emoji
bilan qayta yuboriladi. To'plam: {oddiy emoji: custom_emoji_id}. Postdagi oddiy emoji premium variantiga
almashadi (<tg-emoji emoji-id="...">✅</tg-emoji>), oddiy emoji esa zaxira sifatida ichida qoladi.
"""
import re

MAX = 40
VS16 = "️"
_TAG = re.compile(r"(<[^>]*>)")
_TG_EMOJI = re.compile(r'<tg-emoji emoji-id="\d+">(.*?)</tg-emoji>', re.S)
_ID = re.compile(r"^\d{1,25}$")


def clean(mapping) -> dict[str, str]:
    """Saqlangan to'plamni tekshiradi: kalit qisqa emoji, qiymat raqamli ID."""
    out = {}
    if isinstance(mapping, dict):
        for k, v in list(mapping.items())[:MAX]:
            if isinstance(k, str) and 0 < len(k) <= 10 and not k.isspace() and "<" not in k and "&" not in k \
                    and _ID.match(str(v)):
                out[k] = str(v)
    return out


def _utf16_slice(text: str, offset: int, length: int) -> str:
    raw = text.encode("utf-16-le")
    return raw[offset * 2:(offset + length) * 2].decode("utf-16-le", "replace")


def from_message(text: str, entities: list[dict] | None) -> dict[str, str]:
    """Xabardagi premium emojilar: {oddiy emoji: custom_emoji_id} (Telegram ofsetlari UTF-16 da)."""
    out = {}
    for e in entities or []:
        if e.get("type") == "custom_emoji" and e.get("custom_emoji_id"):
            char = _utf16_slice(text, e["offset"], e["length"]).strip()
            if char:
                out[char] = str(e["custom_emoji_id"])
    return clean(out)


def only_custom(text: str, entities: list[dict] | None) -> bool:
    """Xabar faqat premium emojilardan (va bo'shliqlardan) iboratmi."""
    raw = bytearray(text.encode("utf-16-le"))
    found = False
    for e in entities or []:
        if e.get("type") == "custom_emoji":
            found = True
            raw[e["offset"] * 2:(e["offset"] + e["length"]) * 2] = b" \x00" * e["length"]
    return found and not raw.decode("utf-16-le", "replace").strip()


def apply(html: str, mapping: dict[str, str] | None) -> str:
    """HTML matndagi oddiy emojilarni premium variantiga almashtiradi (teglar ichiga tegmaydi)."""
    mapping = clean(mapping)
    if not html or not mapping:
        return html
    keys = {}
    for k, v in mapping.items():
        keys[k] = v
        keys.setdefault(k.replace(VS16, ""), v)  # ❤ va ❤️ ikkalasi ham bitta emoji
        keys.setdefault(k.replace(VS16, "") + VS16, v)
    pattern = re.compile("|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True) if k))
    parts = _TAG.split(html)
    inside = 0  # mavjud <tg-emoji> yoki <pre>/<code> ichida almashtirmaymiz
    for i, part in enumerate(parts):
        if i % 2:
            low = part.lower()
            if re.match(r"<(tg-emoji|pre|code)\b", low):
                inside += 1
            elif re.match(r"</(tg-emoji|pre|code)>", low):
                inside = max(0, inside - 1)
            continue
        if not inside and part:
            parts[i] = pattern.sub(lambda m: f'<tg-emoji emoji-id="{keys[m[0]]}">{m[0]}</tg-emoji>', part)
    return "".join(parts)


def strip(html: str) -> str:
    """Premium emojilarni oddiy emojiga qaytaradi (kanal rad etsa)."""
    return _TG_EMOJI.sub(r"\1", html or "")


def strip_entities(entities: list[dict] | None) -> list[dict] | None:
    if entities is None:
        return None
    return [e for e in entities if e.get("type") != "custom_emoji"]


def has_custom(entities: list[dict] | None) -> bool:
    return any(e.get("type") == "custom_emoji" for e in entities or [])
