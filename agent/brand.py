"""Mijoz brendi: anketa maydonlari va ulardan agent uchun yo'riqnoma matni."""
import re

FIELDS = {  # maydon: (sarlavha, eng ko'p uzunlik)
    "name": ("Brend (ustoz yoki markaz) nomi", 80),
    "subject": ("Fan", 80),
    "audience": ("Auditoriya", 200),
    "topics": ("Asosiy mavzular", 600),
    "tone": ("Ohang va uslub", 300),
    "goal": ("Kanal maqsadi", 300),
    "avoid": ("Nima qilmaslik kerak", 300),
}
MAX_SAMPLES = 3
SAMPLE_LEN = 1500
STEM = re.compile(r"matem|algebra|geometr|fizik|kimyo|informat|math|physic|chem", re.I)

DEFAULT_TONE = "samimiy, lekin ustozdek aniq va ishonchli; sodda tushuntiriladi; emoji o'rtacha"


def clean(data: dict) -> dict:
    """Anketadan kelgan ma'lumotni tekshiradi va qisqartiradi."""
    out = {}
    if not isinstance(data, dict):
        return out
    for key, (_, limit) in FIELDS.items():
        value = " ".join(str(data.get(key) or "").split())[:limit]
        if value:
            out[key] = value
    samples = data.get("samples")
    if isinstance(samples, list):
        out["samples"] = [str(s).strip()[:SAMPLE_LEN] for s in samples if str(s).strip()][:MAX_SAMPLES]
    if isinstance(data.get("raw"), str) and data["raw"].strip():
        out["raw"] = data["raw"].strip()[:8000]
    return out


def is_complete(brand: dict) -> bool:
    return bool(brand and (brand.get("raw") or (brand.get("subject") and brand.get("audience"))))


def is_stem(brand: dict) -> bool:
    return bool(STEM.search((brand or {}).get("subject", "") + " " + (brand or {}).get("raw", "")[:2000]))


def text(brand: dict, channel_title: str = "", channel_username: str = "") -> str:
    """Agent har bir postni shu matnga qarab yozadi."""
    brand = brand or {}
    if brand.get("raw"):
        return brand["raw"]
    handle = f" (@{channel_username})" if channel_username else ""
    lines = ["# Brend", "", "## Kanal",
             f"- Brend: {brand.get('name') or channel_title or 'Kanal'}",
             f"- Kanal: {channel_title or brand.get('name', '')}{handle}",
             f"- Fan: {brand.get('subject', '')}",
             f"- Auditoriya: {brand.get('audience', '')}"]
    if brand.get("goal"):
        lines.append(f"- Maqsad: {brand['goal']}")
    subject, topics = brand.get("subject", ""), brand.get("topics", "")
    # "Barcha mavzular" kabi umumiy yozuv fansiz qolmasin: mavzular doim fan nomi bilan
    lines += ["", "## Mavzular", f"- {subject}: {topics} (fan dasturi bo'yicha)" if topics and subject
              else f"- {topics or subject} (fan dasturi bo'yicha)", "",
              "## Post turlari (almashtirib turing)"]
    if is_stem(brand):
        lines += ["- Masala yoki savol + bosqichma-bosqich yechim"]
    else:  # aniq bo'lmagan fanlarda "masala yechimi" AI'ni matematikaga tortadi
        lines += [f"- {brand.get('subject') or 'Fan'} bo'yicha savol va uning izohli javobi"]
    lines += ["- Mavzu bo'yicha qisqa qoida + bitta misol",
              "- O'quvchilar ko'p yo'l qo'yadigan xato va uni oldini olish",
              "- Imtihonga tayyorlanish bo'yicha amaliy maslahat", "",
              "## Ohang va uslub",
              "- Til: o'zbek tili (lotin yozuvi), murojaat: \"siz\"",
              f"- Ohang: {brand.get('tone') or DEFAULT_TONE}",
              "- Post uzunligi: 400–1200 belgi",
              "- Oxirida faollikka chorlash: \"Javobingizni izohda yozing\" kabi"]
    if is_stem(brand):
        lines += ["", "## Formulalar",
                  "- Telegram'da LaTeX ishlamaydi: unicode belgilardan foydalaning: x², √, π, ≤, ≥, ≠, ±, ·, °",
                  "- Kasrlarni (a+b)/(c−d) ko'rinishida yozing",
                  "- Har bir yechimni oxirigacha tekshiring"]
    lines += ["", "## Nima qilmaslik kerak",
              "- Tekshirilmagan yoki taxminiy javob bermaslik",
              "- Bo'sh maqtov so'zlari, uzun nazariy ma'ruza, siyosat va fanga aloqasiz mavzular"]
    if brand.get("avoid"):
        lines.append(f"- {brand['avoid']}")
    if brand.get("samples"):
        lines += ["", "## Namuna postlar (muallif uslubi, aynan takrorlamang)"]
        for i, s in enumerate(brand["samples"], 1):
            lines += [f"### Namuna {i}", s]
    return "\n".join(lines)


def card_title(brand: dict, channel_title: str = "") -> str:
    """Rasmlar tepasidagi yozuv."""
    raw = (brand or {}).get("raw", "")
    m = re.search(r"^\s*-\s*Brend:\s*(.+)$", raw, re.M)
    return (brand or {}).get("name") or (m[1].strip() if m else "") or channel_title
