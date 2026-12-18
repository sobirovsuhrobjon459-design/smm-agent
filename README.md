# SMM agent: o'qituvchilar kanallari uchun yordamchi (obuna xizmati)

Bitta umumiy bot (@smmaiagent) ko'p o'qituvchining Telegram kanaliga xizmat qiladi:
- **Jadval bo'yicha postlar:** har bir kanal o'z jadvali bo'yicha post va testlar oladi (kuniga 0–8 ta).
- **Izohlarga javob:** post ostidagi savol va masalalarga kanal egasining uslubida javob beradi.
- **Har bir kanal o'z brendi bilan:** fan, auditoriya, ohang va namuna postlar asosida yozadi.
- **Obuna:** 7 kunlik bepul sinov, keyin oylik to'lov (hozircha to'lov qo'lda tasdiqlanadi).

```
O'qituvchi → botni kanaliga admin qiladi → brend anketasi (Mini App) → 7 kun bepul
                                                       │
Render server ── rejalashtiruvchi (har daqiqa) ──► kanallarga post / test
     │       ── webhook ◄── izohlar guruhlari ──► Claude ──► javob
     └── Postgres: mijozlar, postlar, izohlar jurnali, Claude xarajati
```

## O'qituvchi uchun
1. Botga `/start` → **Kanalga qo'shish** → kanalni tanlang → «Post joylash» huquqini qoldiring.
2. Bot yuborgan **Brend anketasi** tugmasi: fan, auditoriya, uslub, 1–3 ta namuna post.
3. Izohlarga javob kerak bo'lsa: kanalga muhokama guruhi ulang va botni o'sha guruhga qo'shing (bot tugma beradi).
4. Hammasi: postlar jadval bo'yicha chiqadi. Jadval, brend va izohlar jurnali: chatdagi **Panel** tugmasi.

Buyruqlar: matn yozish (shu mavzuda qoralama), `/post`, `/test`, `/reja`, `/holat`, `/kanallar`, `/dizayn`, `/emoji`, `/panel`, `/insta`, `/youtube`, `/reklama`, `/instagram`, `/tahlil`, `/target`.

## Platforma egasi uchun (`TELEGRAM_ADMIN_ID`)
| Buyruq | Nima qiladi |
|---|---|
| `/mijozlar` | Barcha kanallar: holati, muddati, shu oydagi Claude xarajati |
| `/uzaytir 3 30` | 3-mijoz obunasini 30 kunga uzaytiradi (to'lov qabul qilingach) va unga xabar yuboradi |

**Post yozish ko'nikmasi:** `agent/skills/telegram_post.md` — katta kanallar postlaridan olingan tuzilish
(heshteg → qalin sarlavha → kursiv kirish → bir xil markerli ro'yxat → blockquote xulosa → savol → imzo), emoji va
formatlash qoidalari. Claude har bir post va qayta yozishda shunga amal qiladi; uslubni o'zgartirish uchun shu
faylni tahrirlang.

**Premium emoji:** botga premium emojilaringizni yuboring (yoki `/emoji` dan keyin yozing): ular egasining
barcha kanallari uchun saqlanadi va postlardagi oddiy emoji (✅, 📌…) premium variantiga almashadi. Telegram buni
bot egasida Premium bo'lsa shaxsiy chat va guruhlarda ruxsat beradi (Bot API 9.4); kanal rad etsa, post oddiy emoji
bilan chiqadi. O'chirish: `/emoji tozalash`.

**O'z kanallaringiz:** `TELEGRAM_ADMIN_ID` egasi ulagan kanallar obunasiz, muddatsiz va cheklovsiz ishlaydi
(holati «Egasi»). Ulash: botni kanalga admin qiling. Ro'yxat va uzish: `/kanallar` (uzishdan oldin tasdiqlash so'raladi)
yoki Panel → Ko'proq → «Kanalni uzish». Uzilgan kanal qayta ulansa, brend va jadval bilan davom etadi.

## Instagram: tahlil va target
1. Instagram akkaunt **Business yoki Creator** bo'lsin va Facebook sahifaga ulangan bo'lsin.
2. [Graph API Explorer](https://developers.facebook.com/tools/explorer/) da token oling, ruxsatlar:
   `instagram_basic, instagram_manage_insights, pages_show_list, pages_read_engagement, ads_management, business_management`.
3. Botga: `/instagram ulash TOKEN` (xabar darhol o'chiriladi) yoki **Panel → Ko'proq → Instagram** ga tokenni qo'ying.
   Token panelga qayta chiqmaydi. Uzish: `/instagram uzish` yoki paneldagi «Instagram'ni uzish».

Panelda xuddi shu imkoniyatlar: **Tahlil** (ko'rsatkichlar, post turlari, eng yaxshi vaqt, top postlar, Claude tavsiyalari),
**Target** (post → byudjet va maqsad → auditoriyani tahrirlash → tasdiqlab yoqish), **Natijalar** (sarf, qamrov, to'xtatish).

| Buyruq | Nima qiladi |
|---|---|
| `/tahlil` | Oxirgi 30 post: obunachilar, ER, qamrov, post turlari, eng yaxshi vaqt, top postlar + Claude tavsiyalari va 7 kunlik reja |
| `/target [kunlik] [kun] [faollik\|qamrov]` | Postni tanlaysiz → Claude auditoriya taklif qiladi (O'zbekiston, yosh, jins) → **✅ Yoqish** bosilgandagina reklama yoqiladi. Standart: kuniga 3 × 5 kun |
| `/target holat` | Bot yoqgan reklamalar: sarf, qamrov, ko'rish, klik; ⏸ to'xtatish / ▶️ davom ettirish |

Target Meta Marketing API orqali: kampaniya → ad set → creative (mavjud post) → ad avval PAUSED yaratiladi,
oxirida birdaniga yoqiladi; o'rtada xato bo'lsa kampaniya o'chiriladi. Cheklov: kuniga 100 dan, 30 kundan oshmaydi.
Ixtiyoriy: `META_APP_ID` va `META_APP_SECRET` berilsa, qisqa token ~60 kunlik tokenga almashtiriladi;
`META_API_VERSION` (standart `v26.0`).

Yangi mijoz ulanganda, obuna tugashiga 3 kun qolganda va tugaganda bot sizga va mijozga xabar beradi.

## Xarajat (taxminan)
- Claude Haiku 5.5: bitta kanal uchun oyiga ~$1–2 (kuniga 2–4 post va o'rtacha izohlar).
- Har bir kanalning xarajati `usage` jadvaliga yoziladi: `/mijozlar` da ko'rinadi.
- Kanal bo'yicha kunlik izoh chegarasi (standart 100) va bitta odamga soatiga 6 ta javob: spam hisobni oshira olmaydi.

## Server (Render)
| O'zgaruvchi | Ma'nosi |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Umumiy bot tokeni |
| `TELEGRAM_ADMIN_ID` | Platforma egasi (siz) |
| `ANTHROPIC_API_KEY` | Claude API kaliti |
| `DATABASE_URL` | Postgres (Render yoki Neon) |
| `CLAUDE_MODEL`, `REPLY_MODEL` | ixtiyoriy, standart `claude-haiku-5-5` |
| `META_APP_ID`, `META_APP_SECRET` | ixtiyoriy: Instagram tokenini uzoq muddatliga almashtirish |
| `META_API_VERSION` | ixtiyoriy, standart `v26.0` |
| `TELEGRAM_CHANNEL_ID`, `HISTORY_URL` | faqat eski bitta kanalli sozlamani birinchi mijozga ko'chirish uchun |

Start: `python -m agent.server`. Server webhook va «Panel» tugmasini o'zi o'rnatadi.

**Bepul tarif cheklovlari:** bepul server 15 daqiqa so'rovsiz qolsa uxlaydi. `.github/workflows/uygoq.yml`
uni har 10 daqiqada uyg'otadi (GitHub → Variables → `SERVER_URL`). Uxlab qolsa ham, kechikkan post 90 daqiqa ichida chiqadi.
Bepul Render bazasi 30 kunda tugaydi. **Pullik mijozlar bilan ishlashdan oldin** Starter server ($7/oy) va doimiy
baza (Render Basic yoki Neon) ga o'ting.

## Kod tuzilishi
| Fayl | Vazifasi |
|---|---|
| `agent/server.py` | Webhook, Mini App API, rejalashtiruvchini ishga tushirish |
| `agent/bot.py` | Kanal ulash, postlar, qoralamalar, buyruqlar |
| `agent/comments.py` | Izohlarga javob |
| `agent/scheduler.py`, `agent/schedule.py` | Jadval, obuna eslatmalari |
| `agent/db.py` | Baza: mijozlar, postlar, izohlar, xarajat |
| `agent/brand.py` | Brend anketasi → agent yo'riqnomasi |
| `agent/writer.py` | Claude bilan matn yozish |
| `agent/instagram.py` | Instagram: ulash, akkaunt tahlili, target (Meta Graph va Marketing API) |
| `agent/images.py` | Formula, grafik va test rasmlari (1920×1080, 16:9) |
| `agent/webapp.py`, `agent/static/panel.html` | Mini App paneli |
| `agent/migrate.py` | Eski bitta kanalli sozlamani birinchi mijozga ko'chirish |

Testlar: `pip install -r requirements.txt pytest` → `pytest` (SQLite xotirada, internetga chiqmaydi).

## Keyingi bosqichlar
- [x] 1-bosqich: ko'p mijozli tizim, onboarding, brend anketasi, server rejalashtiruvchisi
- [ ] 2-bosqich: Payme/Click orqali to'lov (tashqi sayt), avtomatik uzaytirish
- [ ] 3-bosqich: platforma egasi uchun admin panel (daromad, mijozlar, xarajat)
- [ ] 4-bosqich: beta (5–10 o'qituvchi), keyin ochiq savdo
