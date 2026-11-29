# SMM agent: Telegram kanal

Claude har kuni kanalingiz uchun post va test savoli tayyorlaydi va **avval sizga** Telegram'da qoralama sifatida yuboradi.
Siz tasdiqlasangiz, post belgilangan vaqtda kanalga chiqadi. Server kerak emas, hammasi GitHub Actions'da bepul ishlaydi.

```
08:17 → Claude post + test tayyorlaydi → sizga qoralama keladi → ⏰ / ⚡ / 🔄 / ❌ → kanal (09:00 yoki 19:00 da)
```

## Kontent turlari
- **Matnli post**: brend uslubida, Telegram formatlash bilan.
- **Rasmli post**: kerak bo'lganda Claude formula kartasi yoki funksiya grafigini chizadi (1080×1080, Nunito shrifti, to'q yumshoq uslub), post esa rasm ostida chiqadi.
- **Test**: savol va A–D variantlari chiroyli rasm ko'rinishida, ostida esa Telegram **quiz** so'rovnomasi.
  O'quvchi variantni bosadi va to'g'ri yoki noto'g'ri ekanini darhol ko'radi, qisqa yechim ham chiqadi.
  Har bir testni Claude alohida qayta yechib tekshiradi; javob mos kelmasa, sizga ⚠️ ogohlantirish keladi.

## Bot imkoniyatlari
| Siz | Bot |
|---|---|
| ⏰ Navbatga | Postni navbatdagi bo'sh vaqtda (standart: 09:00 va 19:00) kanalga chiqaradi |
| ⚡ Hozir joylash | Darhol kanalga chiqaradi |
| 🔄 Boshqa variant | Shu mavzuda yangidan yozadi (testda yangi test tuzadi) |
| ❌ O'chirish | Qoralamani o'chiradi |
| Istalgan matn yozasiz | Shu mavzuda qoralama tayyorlaydi |
| Qoralamaga reply: "qisqaroq qil" | Ko'rsatma bo'yicha qayta yozadi |
| `/test [mavzu]` | Rasmli test + quiz |
| `/post [mavzu]` | Post (kerak bo'lsa rasm bilan) |
| `/navbat` | Navbatdagi postlar: hozir chiqarish yoki bekor qilish |
| `/reja` | 7 kunlik kontent reja |
| `/insta [mavzu]` | Instagram uchun rasm + izoh (hozircha qo'lda joylanadi) |
| `/youtube mavzu` | Shorts ssenariysi, sarlavhalar, tavsif va teglar |
| `/reklama maqsad` | Telegram Ads / Instagram reklama matnlari, auditoriya taklifi |

Bot har ~5 daqiqada javob beradi, darhol emas (GitHub jadvali ba'zan biroz kechikadi).
Shoshilinch bo'lsa: Actions → "Bot javoblari" → *Run workflow*.

## Sozlash (telefondan ~15 daqiqa)

**1. Bot yarating.** Telegram'da [@BotFather](https://t.me/BotFather) → `/newbot` → nom bering → **tokenni** saqlab qo'ying.

**2. Botni kanalga admin qiling.** Kanal → Administratorlar → botni qo'shing, "Post joylash" huquqini bering.

**3. O'z ID'ingizni bilib oling.** [@userinfobot](https://t.me/userinfobot) ga yozing, u raqam beradi.

**4. Botga /start yozing.** Aks holda bot sizga xabar yubora olmaydi.

**5. Claude API kaliti.** [console.anthropic.com](https://console.anthropic.com) → API Keys → yangi kalit yarating (balans to'ldiriladi; kuniga bir necha post juda arzon).

**6. GitHub'ga sirlarni qo'shing.** Repo → Settings → Secrets and variables → Actions → *New repository secret*:

| Nomi | Qiymati |
|---|---|
| `ANTHROPIC_API_KEY` | 5-qadamdagi kalit |
| `TELEGRAM_BOT_TOKEN` | 1-qadamdagi token |
| `TELEGRAM_CHANNEL_ID` | `@kanal_nomi` (yopiq kanal bo'lsa `-100...` raqami) |
| `TELEGRAM_ADMIN_ID` | 3-qadamdagi raqam |

Ixtiyoriy sozlamalar (*Variables* bo'limida):

| Nomi | Standart | Ma'nosi |
|---|---|---|
| `POSTS_PER_DAY` | `1` | Kuniga nechta post qoralamasi (0–5) |
| `QUIZZES_PER_DAY` | `1` | Kuniga nechta test qoralamasi (0–5) |
| `PUBLISH_TIMES` | `09:00,19:00` | Navbatdagi postlar chiqadigan vaqtlar (Toshkent). `off` bo'lsa, ⏰ ham darhol joylaydi |
| `CARD_THEME` | `tun` | Rasm uslubi: `tun` (to'q), `krem`, `oq`, `pastel`, `daftar` |
| `CARD_TITLE` | `brand.md` dagi brend nomi | Rasmlar tepasidagi yozuv |
| `CLAUDE_MODEL` | `claude-haiku-5-5` | Claude modeli (arzon). Sifatliroq kerak bo'lsa: `claude-sonnet-5-5` |

**7. `brand.md` faylini to'ldiring.** Bu eng muhim qadam: agent sizning ovozingizda shu fayl asosida yozadi.
Rasmlar tepasidagi nom va `@kanal` ham shu fayldagi "Brend:" va "Kanal:" qatorlaridan olinadi.

**8. Sinab ko'ring.** Actions → "Kunlik qoralama" → *Run workflow*. Bir-ikki daqiqada post va test keladi.
⚡ bosing, keyin "Bot javoblari" → *Run workflow* (yoki 5 daqiqa kuting).

## Eslatmalar
- Tokenlar faqat GitHub Secrets'da turadi, kodga yozilmaydi. Botning buyruqlarini faqat siz (`TELEGRAM_ADMIN_ID`) bera olasiz.
- Repo public: GitHub Actions daqiqalari cheklanmagan, shuning uchun bot har 5 daqiqada tekshiradi.
  Shu sababli `data/` papkasi ham hammaga ko'rinadi: `history.jsonl` (chiqqan postlarning qisqa boshlanishi) va
  `queue.json` (navbatdagi postlar, ular chiqquncha). Maxfiy narsa yo'q, lekin navbatdagi test javobini repo'dan oldindan ko'rish mumkin.
- Kanalga chiqqan postlar `data/history.jsonl` ga yoziladi, agent shu bilan bir mavzuni takrorlamaydi.
- GitHub 60 kun hech o'zgarish bo'lmagan repoda jadvalni to'xtatadi. Post chiqib tursa, bu muammo bo'lmaydi.
- Testlarni lokal ishga tushirish: `pip install -r requirements.txt pytest` → `pytest`.

## Keyingi bosqichlar
- [x] Rasmli test + quiz, formula va grafik rasmlari
- [x] Belgilangan vaqtda chiqarish (navbat)
- [x] YouTube: ssenariy, sarlavha, tavsif, teglar (`/youtube`)
- [x] Reklama matnlari va auditoriya takliflari (`/reklama`)
- [ ] Instagram'ga avtomatik joylash (Graph API; Instagram Business akkaunt va Facebook sahifa kerak). Hozircha `/insta` rasm va izohni tayyorlab beradi, siz qo'lda joylaysiz.
