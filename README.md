# SMM agent: Telegram kanal

Claude har kuni kanalingiz uchun post yozadi va **avval sizga** Telegram'da qoralama sifatida yuboradi.
Siz ✅ bossangiz, post kanalga chiqadi. Server kerak emas, hammasi GitHub Actions'da bepul ishlaydi.

```
08:17 → Claude post yozadi → sizga qoralama keladi → ✅ / 🔄 / ❌ → kanal
```

## Bot imkoniyatlari
| Siz | Bot |
|---|---|
| ✅ Joylash | Postni kanalga chiqaradi |
| 🔄 Boshqa variant | Shu mavzuda yangidan yozadi |
| ❌ O'chirish | Qoralamani o'chiradi |
| Istalgan matn yozasiz | Shu mavzuda qoralama tayyorlaydi |
| Qoralamaga reply: "qisqaroq qil" | Ko'rsatma bo'yicha qayta yozadi |
| `/reja` | 7 kunlik kontent reja |
| `/post` | Mavzuni o'zi tanlab yozadi |

Bot har ~30 daqiqada javob beradi, darhol emas. Shoshilinch bo'lsa: Actions → "Bot javoblari" → *Run workflow*.

## Sozlash (telefondan ~15 daqiqa)

**1. Bot yarating.** Telegram'da [@BotFather](https://t.me/BotFather) → `/newbot` → nom bering → **tokenni** saqlab qo'ying.

**2. Botni kanalga admin qiling.** Kanal → Administratorlar → botni qo'shing, "Post joylash" huquqini bering.

**3. O'z ID'ingizni bilib oling.** [@userinfobot](https://t.me/userinfobot) ga yozing, u raqam beradi.

**4. Botga /start yozing.** Aks holda bot sizga xabar yubora olmaydi.

**5. Claude API kaliti.** [console.anthropic.com](https://console.anthropic.com) → API Keys → yangi kalit yarating (balans to'ldiriladi; kuniga 1–2 post juda arzon).

**6. GitHub'ga sirlarni qo'shing.** Repo → Settings → Secrets and variables → Actions → *New repository secret*:

| Nomi | Qiymati |
|---|---|
| `ANTHROPIC_API_KEY` | 5-qadamdagi kalit |
| `TELEGRAM_BOT_TOKEN` | 1-qadamdagi token |
| `TELEGRAM_CHANNEL_ID` | `@kanal_nomi` (yopiq kanal bo'lsa `-100...` raqami) |
| `TELEGRAM_ADMIN_ID` | 3-qadamdagi raqam |

Ixtiyoriy (*Variables* bo'limida): `POSTS_PER_DAY` (kuniga nechta qoralama, 1–5), `CLAUDE_MODEL`.

**7. `brand.md` faylini to'ldiring.** Bu eng muhim qadam: agent sizning ovozingizda shu fayl asosida yozadi.

**8. Sinab ko'ring.** Actions → "Kunlik qoralama" → *Run workflow*. Bir daqiqada qoralama keladi.
✅ bosing, keyin "Bot javoblari" → *Run workflow* (yoki 30 daqiqa kuting).

## Eslatmalar
- Tokenlar faqat GitHub Secrets'da turadi, kodga yozilmaydi. Botning buyruqlarini faqat siz (`TELEGRAM_ADMIN_ID`) bera olasiz.
- Kanalga chiqqan postlar `data/history.jsonl` ga yoziladi, agent shu bilan bir mavzuni takrorlamaydi.
- Repo private: GitHub oyiga 2000 bepul daqiqa beradi. Shunga sig'ishi uchun bot har 30 daqiqada tekshiradi (`poll.yml`). Tezroq kerak bo'lsa, reponi public qilib, `*/30` ni `*/15` ga o'zgartirish mumkin.
- GitHub 60 kun hech o'zgarish bo'lmagan repoda jadvalni to'xtatadi. Post chiqib tursa, bu muammo bo'lmaydi.

## Keyingi bosqichlar
- [ ] Instagram (Graph API orqali post va Reels)
- [ ] YouTube: ssenariy, sarlavha, tavsif, teglar
- [ ] Target: reklama matnlari va auditoriya takliflari (ishga tushirishni faqat siz tasdiqlaysiz)
