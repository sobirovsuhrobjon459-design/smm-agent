"""Claude bilan post yozish."""
import anthropic

from . import config

FORMAT_RULES = """\
Javob formati:
- Faqat tayyor post matnini qaytaring: kirish so'zlari, izoh va "Mana post:" kabi gaplar yozmang.
- Telegram HTML formatidan foydalaning, faqat shu teglar mumkin: <b>, <i>, <u>, <s>, <a href="...">, <code>, <blockquote>, <tg-spoiler>.
- Markdown (**qalin**, # sarlavha) ishlatmang.
- Matnda <, > yoki & belgisi kerak bo'lsa, &lt; &gt; &amp; deb yozing.
- Post 1500 belgidan oshmasin."""


def _system() -> str:
    return (
        "Siz shaxsiy brend uchun Telegram kanal yurituvchi SMM mutaxassissiz. "
        "Postlarni muallifning o'zi yozgandek, uning ovozi va uslubida yozasiz.\n\n"
        "<brend>\n" + config.brand() + "\n</brend>\n\n" + FORMAT_RULES
    )


def _ask(prompt: str, max_tokens: int = 1500, client=None) -> str:
    client = client or anthropic.Anthropic()
    msg = client.messages.create(
        model=config.model(),
        max_tokens=max_tokens,
        system=_system(),
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(block.text for block in msg.content if block.type == "text").strip()
    if not text:
        raise RuntimeError("Claude bo'sh javob qaytardi")
    return text


def _recent_block(recent: list[str]) -> str:
    if not recent:
        return ""
    lines = "\n".join(f"- {r}" for r in recent)
    return f"\n\nYaqinda chiqqan postlar (mavzu va boshlanishini takrorlamang):\n{lines}"


def write_post(topic: str | None = None, recent: list[str] | None = None, client=None) -> str:
    if topic:
        prompt = f"Shu mavzuda bitta Telegram post yozing: {topic}"
    else:
        prompt = ("Brend faylidagi mavzulardan birini tanlab, bitta Telegram post yozing. "
                  "Foydali, o'qishli va oxirida auditoriyani faollikka (izoh, fikr, ulashish) undaydigan bo'lsin.")
    return _ask(prompt + _recent_block(recent or []), client=client)


def rewrite(draft: str, instruction: str | None = None, client=None) -> str:
    if instruction:
        prompt = f"Mana qoralama post:\n\n{draft}\n\nUni shu ko'rsatma bo'yicha qayta yozing: {instruction}"
    else:
        prompt = (f"Mana qoralama post:\n\n{draft}\n\nShu mavzuda butunlay boshqacha yondashuv, "
                  "boshqa boshlanish va boshqa tuzilish bilan yangi variant yozing.")
    return _ask(prompt, client=client)


def content_plan(recent: list[str] | None = None, client=None) -> str:
    prompt = ("Kanal uchun keyingi 7 kunlik kontent reja tuzing. Har kun uchun: kun, mavzu, "
              "post turi (maslahat, shaxsiy hikoya, savol-javob, so'rovnoma, xato va saboq va h.k.) "
              "va bir qatorli g'oya. Turlarni aralashtiring. Bu post emas, reja: oxirida qisqa izoh "
              "yozishingiz mumkin, lekin 1500 belgidan oshirmang.")
    return _ask(prompt + _recent_block(recent or []), max_tokens=2000, client=client)
