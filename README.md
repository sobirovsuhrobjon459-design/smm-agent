# SMM agent: Telegram kanal

Agent kanalingizni o'zi yuritadi:
- **Jadval bo'yicha postlar** chiqaradi (standart: kuniga 4 ta, 08:05, 13:05, 17:05, 21:05; post va test almashib turadi).
  Vaqtlar, soni va turi panelda o'zgartiriladi. Tasdiqlash kerak emas.
- **Post ostidagi izohlarga darhol javob beradi.** Savol, masala va test javoblariga javob yozadi, "rahmat", emoji va spamga javob bermaydi.
  O'quvchi masala rasmini yuborsa, rasmni ham o'qiydi. Javob bera olmasa (kurs narxi, noaniq savol), sizga havola bilan xabar yuboradi.

```
GitHub Actions (bepul)  ── kuniga 4 marta ──►  kanal: post / test (rasm + quiz)
                                                   │ izoh
Render server (webhook) ◄──── Telegram ◄──────────┘
        └─► Claude ─► izohga javob (1–5 soniyada)
```

## Xarajat (taxminan)
Standart model: **Claude Haiku 5.5** ($0.10 / $0.50 har 1 mln token).

| Ish | Hajm | Oyiga |
|---|---|---|
| Postlar va testlar | 120 ta | ~$0.30 |
| Izohlarga javob | kuniga ~50 ta | ~$0.50–1 |

Kuniga ko'pi bilan `REPLY_DAILY_LIMIT` (standart 200) ta izoh Claude'ga yuboriladi. Bitta odamga soatiga 6 tadan ortiq javob berilmaydi.
Shu sababli spam hisobni oshira olmaydi. Render serveri bepul tarifda ishlaydi (pastga qarang).

## Kontent turlari
- **Matnli post**: brend uslubida, Telegram formatlash bilan.
- **Rasmli post**: kerak bo'lganda formula kartasi yoki funksiya grafigi (1080×1080), matn rasm ostida.
- **Test**: savol va A–D variantlari rasmda, ostida Telegram **quiz** so'rovnomasi.
  Har bir testni Claude alohida qayta yechib tekshiradi. Javob mos kelmasa, test kanalga **chiqmaydi**:
  o'rniga oddiy post chiqadi, sizga esa ⚠️ xabar keladi.

## Bot buyruqlari (faqat siz, `TELEGRAM_ADMIN_ID`)
| Siz | Bot |
|---|---|
| Istalgan matn yozasiz | Shu mavzuda qoralama: ⚡ kanalga joylash / 🔄 boshqa variant / ❌ o'chirish |
| Qoralamaga reply: "qisqaroq qil" | Ko'rsatma bo'yicha qayta yozadi |
| `/post [mavzu]`, `/test [mavzu]` | Qo'lda post yoki test qoralamasi |
| `/reja` | 7 kunlik kontent reja |
| `/insta [mavzu]` | Instagram uchun rasm + izoh (qo'lda joylanadi) |
| `/youtube mavzu` | Shorts ssenariysi, sarlavhalar, tavsif va teglar |
| `/reklama maqsad` | Reklama matnlari, auditoriya taklifi |
| `/holat` | Hamma narsa ulanganini tekshiradi: kanal, izohlar guruhi, server |
| `/panel` yoki chatdagi **Panel** tugmasi | Boshqaruv paneli (pastga qarang) |

## Boshqaruv paneli (Telegram Mini App)
Bot chatidagi **Panel** tugmasi Telegram ichida panelni ochadi. Panel faqat sizga ochiladi: Telegram imzosi tekshiriladi.
- **Bugun:** chiqqan postlar, keyingi post vaqti, izohlarga javoblar soni, sizni kutayotgan savollar. "Hozir post/test chiqarish" tugmalari ham shu yerda.
- **Postlar:** mavzu bo'yicha qoralama yaratish, oxirgi postlar va ularning kanaldagi havolasi.
- **Izohlar:** bot kimga nima deb javob bergani. Bot xato qilsa, shu yerdan izohni ochib, o'zingiz tuzatasiz.
- **Sozlamalar:** post jadvali (kuniga 0–8 ta, har biri uchun vaqt va tur: post yoki test), izohlarga javobni
  yoqish/o'chirish, kunlik chegara.

Sozlamalar bot chatidagi **qadalgan xabarda** saqlanadi: baza kerak emas va server uxlasa ham yo'qolmaydi.
Bu xabarni o'chirmang va pindan olmang. GitHub Actions har 15 daqiqada shu jadvalni tekshiradi va vaqti kelgan postni chiqaradi.

Izohlar jurnali va post tarixi Render'dagi bepul PostgreSQL bazasida (`smm-agent-db`) saqlanadi.
Blueprint uni server bilan birga yaratadi va `DATABASE_URL` ni o'zi ulaydi.
Bepul Render bazasi **30 kundan keyin tugaydi**: Render → New → Postgres (Free) bilan yangisini yarating va
smm-agent → Environment → `DATABASE_URL` ga uning *Internal Database URL* ini qo'ying. Faqat izohlar jurnali yo'qoladi,
postlar, sozlamalar va bot ishlayveradi. Baza umuman bo'lmasa ham hammasi ishlaydi.

## Sozlash

**1. Bot va kanal.** [@BotFather](https://t.me/BotFather) → `/newbot` → **tokenni** saqlang.
Botni kanalga admin qiling ("Post joylash" huquqi bilan). [@userinfobot](https://t.me/userinfobot) dan o'z ID'ingizni oling, botga `/start` yozing.

**2. Izohlar guruhi.** Kanal → Tahrirlash → **Muhokama** (Discussion) → guruh yarating yoki tanlang.
Botni shu **guruhga qo'shing va admin qiling**. Shunda bot izohlarni ko'radi va ularga javob yoza oladi.

**3. Claude API kaliti.** [console.anthropic.com](https://console.anthropic.com) → API Keys → kalit yarating va balansni to'ldiring ($5 bir necha oyga yetadi).

**4. GitHub sirlari** (postlar uchun). Repo → Settings → Secrets and variables → Actions → *New repository secret*:

| Nomi | Qiymati |
|---|---|
| `ANTHROPIC_API_KEY` | 3-qadamdagi kalit |
| `TELEGRAM_BOT_TOKEN` | 1-qadamdagi token |
| `TELEGRAM_CHANNEL_ID` | `@kanal_nomi` (yopiq kanal bo'lsa `-100...` raqami) |
| `TELEGRAM_ADMIN_ID` | 1-qadamdagi raqam |

**5. Render serveri** (izohlar va buyruqlar uchun). [render.com](https://render.com) → **New → Blueprint** → shu repo'ni tanlang.
Render `render.yaml` ni o'qiydi: server va bazani yaratadi, 4 ta qiymatni so'raydi (4-qadamdagi bilan bir xil).
Render bitta akkauntga bitta bepul baza beradi: akkauntda boshqa bepul baza bo'lsa, smm-agent uchun alohida akkaunt oching.
Server ishga tushgach, webhook'ni o'zi o'rnatadi. Botga `/holat` yozing: hammasi ✅ bo'lishi kerak.

- **Bepul tarif:** server 15 daqiqa jim tursa uxlaydi. Shunda keyingi birinchi izohga javob ~1 daqiqada keladi, keyingilari darhol.
- **Starter tarif ($7/oy):** server uxlamaydi, har doim darhol javob beradi. Render → smm-agent → Settings → Instance Type.

**6. `brand.md` ni to'ldiring.** Agent sizning ovozingizda shu fayl asosida yozadi.

**7. Sinab ko'ring.** Actions → "Avtomatik post" → *Run workflow* (post yoki test tanlang). Kanalga post chiqadi.
Keyin post ostiga savol yozib ko'ring.

### Ixtiyoriy sozlamalar
GitHub → *Variables* (postlar uchun) yoki Render → *Environment* (izohlar uchun):

| Nomi | Standart | Ma'nosi |
|---|---|---|
| `AUTO_PLAN` | `post,test,post,test` | Boshlang'ich jadvaldagi turlar (keyin panelda o'zgartiriladi) |
| `CLAUDE_MODEL` | `claude-haiku-5-5` | Post yozadigan model |
| `REPLY_MODEL` | `CLAUDE_MODEL` bilan bir xil | Izohlarga javob yozadigan model (Render) |
| `REPLY_DAILY_LIMIT` | `200` | Kuniga ko'pi bilan nechta izoh Claude'ga yuboriladi (Render) |
| `CARD_TITLE`, `CARD_THEME` | `brand.md` dagi nom | Rasmlar tepasidagi yozuv va rang mavzusi |

Post vaqtlari, soni va turi: panel → Sozlamalar → Post jadvali.

## Eslatmalar
- Tokenlar faqat GitHub Secrets va Render Environment'da turadi, kodga yozilmaydi.
- Repo public: `data/history.jsonl` hammaga ko'rinadi. Unda chiqqan postlar mazmuni, test javoblari va yechimlari bor.
  Server izohlarga javob berayotganda postda nima bo'lganini shu fayldan biladi.
- Bot o'quvchilar o'zaro yozishgan gaplarga, sizning izohlaringizga va boshqa botlarga javob bermaydi.
- Post belgilangan vaqtdan keyin ~15 daqiqa ichida chiqadi. GitHub tekshiruvni o'tkazib yuborsa,
  keyingi tekshiruvlar 90 daqiqa ichida baribir chiqaradi.
- Testlarni lokal ishga tushirish: `pip install -r requirements.txt pytest` → `pytest`.

## Keyingi bosqichlar
- [x] Kuniga 4 ta avtomatik post (post + test)
- [x] Izohlarga darhol javob (rasmli izohlar ham)
- [x] Boshqaruv paneli (Telegram Mini App) va Render bazasi
- [ ] Instagram'ga avtomatik joylash (Graph API)
