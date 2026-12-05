"""Kontent uchun rasmlar: test kartasi, formula kartasi va funksiya grafigi.

Hammasi 1920×1080 px (16:9, yotiq format). Standart uslub: "daftar" (oq, katakli). Bir nechta tayyor uslub (mavzu) bor, ular
CARD_THEME sozlamasi bilan tanlanadi. Formulalar matplotlib mathtext bilan chiziladi, LaTeX shart emas.
"""
import io
import os
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.colors import to_rgb  # noqa: E402
from matplotlib.mathtext import MathTextParser  # noqa: E402
from matplotlib.patches import Circle, FancyBboxPatch  # noqa: E402

FONT_DIR = Path(__file__).resolve().parent / "fonts"
for _f in sorted(FONT_DIR.glob("*.ttf")):
    font_manager.fontManager.addfont(str(_f))
_HAS_NUNITO = any(f.name == "Nunito" for f in font_manager.fontManager.ttflist)
_FAMILY = "Nunito" if _HAS_NUNITO else "DejaVu Sans"

plt.rcParams.update({
    "font.family": _FAMILY,
    "mathtext.fontset": "custom" if _HAS_NUNITO else "dejavusans",
    "mathtext.rm": _FAMILY,
    "mathtext.sf": _FAMILY,
    "mathtext.it": f"{_FAMILY}:italic",
    "mathtext.bf": f"{_FAMILY}:weight=800",
    "mathtext.cal": f"{_FAMILY}:italic",  # mathcal{...} uchun (aks holda "cursive" shrifti qidiriladi)
    "mathtext.fallback": "stixsans",  # √, ≤, ∞ kabi belgilar Nunito'da bo'lmasa
})

W, H = 1920, 1080  # 16:9
TOP, BOTTOM = 250, H - 120  # kontent maydoni (sarlavha va pastki yozuv orasida)
MX = 100  # chap/o'ng chekka
LETTERS = "ABCD"
REGULAR, SEMI, HEAVY = 400, 600, 800

# Uslublar. bg2 bo'lsa fon gradient bo'ladi; decor: "circle" | "glow" | "grid" | "dots" | "lines" | "stripe" | "none";
# options: "card" (alohida kartalar) yoki "list" (chiziqlar bilan ajratilgan ro'yxat).
THEMES = {
    "krem": dict(bg="#F8F5F0", bg2=None, card="#FFFFFF", border="#ECE6DC", ink="#2F3A3D", muted="#A0A7AA",
                 accent="#5E8B7E", accent_soft="#E4EEE9", decor="circle", decor_color="#EEE8DE",
                 shadow=False, options="card", lines=["#5E8B7E", "#D9896A", "#7A8FC9", "#B58BC0"]),
    "oq": dict(bg="#FFFFFF", bg2=None, card="#FFFFFF", border="#E9EBEE", ink="#16181D", muted="#9BA1A9",
               accent="#16181D", accent_soft="#F2F3F5", decor="none", decor_color=None,
               shadow=False, options="list", lines=["#16181D", "#E4572E", "#2D7DD2", "#8E8E93"]),
    "pastel": dict(bg="#EEE9FF", bg2="#FFEDE3", card="#FFFFFF", border="#FFFFFF", ink="#2D2A3E", muted="#9B97B0",
                   accent="#7B6CF6", accent_soft="#E3DEFF", decor="none", decor_color=None,
                   shadow=True, options="card", lines=["#7B6CF6", "#F08A6C", "#45B69C", "#E7A93B"]),
    "tun": dict(bg="#151922", bg2="#1F2636", card="#222A39", border="#2C3546", ink="#ECEFF4", muted="#7D879A",
                accent="#8FD3C1", accent_soft="#24403B", decor="glow", decor_color="#8FD3C1",
                shadow=False, options="card", lines=["#8FD3C1", "#F2A98C", "#9DB4FF", "#E5C07B"]),
    "daftar": dict(bg="#FCFCFA", bg2=None, card="#FFFFFF", border="#D3DEEB", ink="#1F3B70", muted="#8C9BB3",
                   accent="#2F5BB7", accent_soft="#E6EEFA", decor="grid", decor_color="#E4ECF5",
                   shadow=False, options="card", lines=["#2F5BB7", "#D9534F", "#2E9C6A", "#9B59B6"]),
    "qogoz": dict(bg="#FFFDF6", bg2=None, card="#FFFFFF", border="#E8E1CC", ink="#2B2B2B", muted="#9A9483",
                  accent="#C0392B", accent_soft="#F7E3DF", decor="lines", decor_color="#DCE6F2",
                  shadow=False, options="list", lines=["#2B5BA8", "#C0392B", "#2E8B57", "#8E44AD"]),
    "doska": dict(bg="#24382F", bg2="#1B2B24", card="#2D463B", border="#3C5A4D", ink="#F1EFE6", muted="#9FB3A9",
                  accent="#F3D98B", accent_soft="#3F5D4F", decor="none", decor_color=None,
                  shadow=False, options="card", lines=["#F3D98B", "#FFFFFF", "#F2A0A0", "#9FD3F2"]),
    "okean": dict(bg="#E3F2FA", bg2="#F6FBFE", card="#FFFFFF", border="#D3E8F3", ink="#12354A", muted="#7F9DB0",
                  accent="#1B8BC4", accent_soft="#DCEFF9", decor="circle", decor_color="#D2EAF6",
                  shadow=True, options="card", lines=["#1B8BC4", "#F07A5A", "#2BAE8E", "#7A6FD6"]),
    "yalpiz": dict(bg="#EFFAF5", bg2=None, card="#FFFFFF", border="#D5EFE3", ink="#173B30", muted="#84A699",
                   accent="#1F9D74", accent_soft="#DDF3EA", decor="dots", decor_color="#C8E6D8",
                   shadow=False, options="card", lines=["#1F9D74", "#E0754F", "#3C7DD9", "#B7791F"]),
    "quyosh": dict(bg="#FFF8E7", bg2="#FFE9D2", card="#FFFFFF", border="#FBE3C2", ink="#3B2A12", muted="#B19A7A",
                   accent="#E07B16", accent_soft="#FFE9CC", decor="circle", decor_color="#FDE3BC",
                   shadow=True, options="card", lines=["#E07B16", "#C2410C", "#2F80ED", "#16A34A"]),
    "atirgul": dict(bg="#FFF1F3", bg2=None, card="#FFFFFF", border="#F8D9DF", ink="#3D1F27", muted="#B0909A",
                    accent="#D9466F", accent_soft="#FCE1E8", decor="dots", decor_color="#F4CED8",
                    shadow=False, options="card", lines=["#D9466F", "#6C5CE7", "#14A38B", "#E09F3E"]),
    "limon": dict(bg="#FAFDEB", bg2=None, card="#FFFFFF", border="#E7F0C3", ink="#2A3312", muted="#9AA37A",
                  accent="#5F8C0A", accent_soft="#EEF6D2", decor="stripe", decor_color="#8DC21F",
                  shadow=False, options="list", lines=["#5F8C0A", "#E4572E", "#2D7DD2", "#9B59B6"]),
    "kosmos": dict(bg="#1A1530", bg2="#2A1F4A", card="#2A2347", border="#3A3160", ink="#EEEAFB", muted="#8E86AE",
                   accent="#B79CFF", accent_soft="#3A2F66", decor="glow", decor_color="#B79CFF",
                   shadow=False, options="card", lines=["#B79CFF", "#FF9FC2", "#7FE0D0", "#FFD37A"]),
    "dengiz": dict(bg="#0E2A47", bg2="#133B63", card="#16395E", border="#22496F", ink="#EAF2FB", muted="#8FA8C2",
                   accent="#5CC8FF", accent_soft="#1C4A73", decor="dots", decor_color="#1F4A74",
                   shadow=False, options="card", lines=["#5CC8FF", "#FFB86B", "#7EE2A8", "#FF8FA3"]),
    "grafit": dict(bg="#1E1F22", bg2=None, card="#2A2B2F", border="#3A3B40", ink="#F2F2F2", muted="#8D8F96",
                   accent="#FF8A3D", accent_soft="#43342A", decor="stripe", decor_color="#FF8A3D",
                   shadow=False, options="list", lines=["#FF8A3D", "#5CC8FF", "#7EE2A8", "#E5E5E5"]),
}
DEFAULT_THEME = "daftar"  # oq, katakli daftar ko'rinishi


def default_theme() -> str:
    """Kanal o'z dizaynini tanlamagan bo'lsa: Render'dagi CARD_THEME yoki DEFAULT_THEME."""
    name = os.environ.get("CARD_THEME", "").strip().lower()
    return name if name in THEMES else DEFAULT_THEME


def theme(name: str | None = None) -> dict:
    name = (name or "").strip().lower()
    return THEMES.get(name) or THEMES[default_theme()]


_previews: dict[str, bytes] = {}


def preview_png(name: str) -> bytes:
    """Dizayn namunasi (kichik test kartasi): botda va panelda tanlash uchun. Xotirada saqlanadi."""
    if name not in THEMES:
        raise RenderError("Bunday dizayn yo'q")
    if name not in _previews:
        png = quiz_card(r"$x^{2}-5x+6=0$ tenglama ildizlari yig'indisini toping.", ["$5$", "$6$", "$-5$", "$1$"],
                        "Namuna", "Sukhrobmath", "@kanal", theme_name=name, dpi=50)
        _previews[name] = png
    return _previews[name]


_parser = MathTextParser("path")
_MATH = re.compile(r"\$[^$]+\$")
_FIXES = [
    (r"\dfrac", r"\frac"), (r"\tfrac", r"\frac"), (r"\displaystyle", ""),
    (r"\text{", r"\mathrm{"), (r"\textbf{", r"\mathbf{"), (r"\operatorname{", r"\mathrm{"),
    (r"\le ", r"\leq "), (r"\ge ", r"\geq "), (r"\lt", "<"), (r"\gt", ">"),
]
_UNICODE = [
    (r"\cdot", "·"), (r"\times", "×"), (r"\div", "÷"), (r"\pi", "π"), (r"\leq", "≤"), (r"\geq", "≥"),
    (r"\neq", "≠"), (r"\pm", "±"), (r"\infty", "∞"), (r"\circ", "°"), (r"\in", "∈"), (r"\alpha", "α"),
    (r"\beta", "β"), (r"\sqrt", "√"), (r"\left", ""), (r"\right", ""),
]


class RenderError(ValueError):
    pass


# --- matn tayyorlash ---------------------------------------------------------------------------

def _plain_math(seg: str) -> str:
    """Chizib bo'lmaydigan formulani o'qiladigan oddiy matnga aylantiradi."""
    s = seg.strip("$")
    s = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", s)
    for a, b in _UNICODE:
        s = s.replace(a, b)
    s = s.replace("^{2}", "²").replace("^2", "²").replace("^{3}", "³").replace("^3", "³")
    s = re.sub(r"\\[a-zA-Z]+", "", s)
    return s.replace("{", "").replace("}", "").replace("\\", "").replace("$", "")


def safe_text(text: str) -> str:
    """$...$ formulalarni tekshiradi: matplotlib chiza olmasa, oddiy matnga aylantiradi."""
    def plain(part: str) -> str:
        if "\\" in part:  # $ siz yozilib qolgan LaTeX buyruqlari
            part = _plain_math(part)
        return part.replace("$", r"\$")

    out, pos = [], 0
    for m in _MATH.finditer(text):
        out.append(plain(text[pos:m.start()]))
        seg = m.group(0)
        for a, b in _FIXES:
            seg = seg.replace(a, b)
        try:
            _parser.parse(seg, dpi=72)
            out.append(seg)
        except Exception:
            out.append(_plain_math(seg))
        pos = m.end()
    out.append(plain(text[pos:]))
    return "".join(out)


def _words(text: str) -> list[str]:
    # Formula ichidagi bo'shliqlarda qatorni bo'lmaslik uchun ularni vaqtincha almashtiramiz.
    protected = _MATH.sub(lambda m: m.group(0).replace(" ", "\x00"), text)
    return [w.replace("\x00", " ") for w in protected.split()]


class _Canvas:
    """1920×1080 px (16:9) rasm; koordinatalar pikselda, y pastga qarab o'sadi."""

    def __init__(self, t: dict):
        self.t = t
        self.fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
        self.fig.patch.set_facecolor(t["bg"])
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, W)
        self.ax.set_ylim(H, 0)
        self.ax.axis("off")
        self.renderer = self.fig.canvas.get_renderer()
        self._background()

    def _background(self):
        t = self.t
        if t["bg2"]:  # yumshoq diagonal gradient
            a, b = np.array(to_rgb(t["bg"])), np.array(to_rgb(t["bg2"]))
            g = np.linspace(0, 1, 256)
            k = (g[None, :] + g[:, None]) / 2
            img = a[None, None, :] * (1 - k[..., None]) + b[None, None, :] * k[..., None]
            self.ax.imshow(img, extent=[0, W, H, 0], zorder=0, interpolation="bicubic")
            self.ax.set_xlim(0, W)
            self.ax.set_ylim(H, 0)
        if t["decor"] == "circle":
            self.ax.add_patch(Circle((W - 80, 40), 280, facecolor=t["decor_color"], edgecolor="none", zorder=0))
        elif t["decor"] == "glow":
            for r, al in ((420, 0.04), (300, 0.05), (190, 0.06)):
                self.ax.add_patch(Circle((W - 40, 20), r, facecolor=t["decor_color"], alpha=al,
                                         edgecolor="none", zorder=0))
        elif t["decor"] == "grid":
            for v in range(0, W + 1, 36):
                self.ax.plot([v, v], [0, H], color=t["decor_color"], linewidth=1, zorder=0)
            for v in range(0, H + 1, 36):
                self.ax.plot([0, W], [v, v], color=t["decor_color"], linewidth=1, zorder=0)
        elif t["decor"] == "dots":  # nuqtali daftar
            xs, ys = np.meshgrid(np.arange(24, W, 48), np.arange(24, H, 48))
            self.ax.scatter(xs.ravel(), ys.ravel(), s=9, color=t["decor_color"], linewidths=0, zorder=0)
        elif t["decor"] == "lines":  # chiziqli daftar: ko'k qatorlar va qizil hoshiya
            for v in range(54, H + 1, 54):
                self.ax.plot([0, W], [v, v], color=t["decor_color"], linewidth=1.2, zorder=0)
            self.ax.plot([MX - 36, MX - 36], [0, H], color=t["accent"], alpha=0.45, linewidth=2, zorder=0)
        elif t["decor"] == "stripe":  # chap chetda rangli tasma
            self.ax.add_patch(FancyBboxPatch((0, 0), 18, H, boxstyle="square,pad=0", facecolor=t["decor_color"],
                                             edgecolor="none", zorder=0))

    def size(self, text: str, fontsize: float, weight=REGULAR) -> tuple[float, float]:
        tx = self.ax.text(0, 0, text, fontsize=fontsize, fontweight=weight)
        bb = tx.get_window_extent(self.renderer)
        tx.remove()
        return bb.width, bb.height

    def wrap(self, text: str, fontsize: float, max_w: float, weight=REGULAR) -> list[str]:
        lines = []
        for para in text.split("\n"):
            cur = ""
            for w in _words(para):
                cand = f"{cur} {w}" if cur else w
                if cur and self.size(cand, fontsize, weight)[0] > max_w:
                    lines.append(cur)
                    cur = w
                else:
                    cur = cand
            lines.append(cur)
        return lines

    def _line_h(self, ln, fontsize, weight) -> float:
        base = fontsize * 1.39 * 1.5
        if not ln:
            return base * 0.6
        return max(base, self.size(ln, fontsize, weight)[1] + fontsize * 0.7)

    def block_height(self, lines, fontsize, weight=REGULAR) -> float:
        return sum(self._line_h(ln, fontsize, weight) for ln in lines)

    def draw_lines(self, x, y, lines, fontsize, color=None, weight=REGULAR, ha="left") -> float:
        for ln in lines:
            h = self._line_h(ln, fontsize, weight)
            if ln:
                self.ax.text(x, y + h / 2, ln, fontsize=fontsize, color=color or self.t["ink"], fontweight=weight,
                             ha=ha, va="center", zorder=3)
            y += h
        return y

    def box(self, x, y, w, h, face=None, edge=None, radius=30, lw=1.6, shadow=None):
        t = self.t
        if shadow if shadow is not None else t["shadow"]:
            for grow, al in ((10, 0.025), (6, 0.035), (3, 0.045)):  # yumshoq soya
                self.ax.add_patch(FancyBboxPatch((x - grow / 2, y + 10 - grow / 2), w + grow, h + grow,
                                                 boxstyle=f"round,pad=0,rounding_size={radius + grow / 2}",
                                                 facecolor="#3A2F6B", alpha=al, edgecolor="none", zorder=1))
        self.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
                                         facecolor=face or t["card"], edgecolor=edge or t["border"],
                                         linewidth=lw, zorder=1))

    def header(self, brand: str, handle: str, badge: str | None = None):
        t = self.t
        if brand:
            self.ax.text(MX, 96, brand, fontsize=26, color=t["ink"], fontweight=HEAVY, va="center", zorder=3)
        if handle:
            self.ax.text(W - MX, 96, handle, fontsize=19, color=t["accent"], fontweight=SEMI,
                         va="center", ha="right", zorder=3)
        if badge:
            bw, _ = self.size(badge, 17, SEMI)
            self.box(MX, 140, bw + 48, 52, face=t["accent_soft"], edge="none", radius=26, lw=0, shadow=False)
            self.ax.text(MX + 24, 166, badge, fontsize=17, color=t["accent"], fontweight=SEMI, va="center", zorder=3)

    def footer(self, text: str):
        self.ax.text(W / 2, H - 60, text, fontsize=17, color=self.t["muted"], ha="center", va="center", zorder=3)

    def png(self, dpi: int = 100) -> bytes:
        buf = io.BytesIO()
        self.fig.savefig(buf, format="png", dpi=dpi, facecolor=self.t["bg"])
        plt.close(self.fig)
        return buf.getvalue()


# --- test kartasi ------------------------------------------------------------------------------

def quiz_card(question: str, options: list[str], topic: str = "", brand: str = "", handle: str = "",
              theme_name: str | None = None, dpi: int = 100) -> bytes:
    if len(options) != 4:
        raise RenderError("Testda 4 ta variant bo'lishi kerak")
    t = theme(theme_name)
    as_list = t["options"] == "list"
    c = _Canvas(t)
    try:
        c.header(brand, handle, f"Test · {topic}" if topic else "Test")
        q = safe_text(question)
        opts = [safe_text(o) for o in options]
        top, bottom = TOP, BOTTOM
        # Yotiq format: chapda savol, o'ngda variantlar (pastma-past).
        gutter = 80
        col_w = (W - 2 * MX - gutter) / 2
        qx, ox = MX, MX + col_w + gutter
        for fs in (46, 42, 39, 36, 33, 30, 28, 26, 24, 22, 20, 18):
            q_lines = c.wrap(q, fs, col_w)
            q_h = c.block_height(q_lines, fs)
            ofs = fs * 0.88
            o_lines = [c.wrap(o, ofs, col_w - 140) for o in opts]
            min_h = 104 if as_list else 116
            rows = [max(c.block_height(ls, ofs) + (28 if as_list else 44), min_h) for ls in o_lines]
            row_gap = 0 if as_list else 24
            o_h = sum(rows) + row_gap * 3
            if top + max(q_h, o_h) <= bottom:
                break

        c.draw_lines(qx, top + max(0, (bottom - top - q_h) * 0.45), q_lines, fs)

        y = top + max(0, (bottom - top - o_h) * 0.45)
        for i, ls in enumerate(o_lines):
            bx, by, bh = ox, y + sum(rows[:i]) + row_gap * i, rows[i]
            if as_list:  # ingichka ajratuvchi chiziqlar, harf oddiy qalin yozuvda
                c.ax.plot([bx, bx + col_w], [by, by], color=t["border"], linewidth=1.6, zorder=1)
                if i == 3:
                    c.ax.plot([bx, bx + col_w], [by + bh, by + bh], color=t["border"], linewidth=1.6, zorder=1)
                c.ax.text(bx + 4, by + bh / 2, LETTERS[i], fontsize=ofs * 0.9, color=t["muted"], fontweight=HEAVY,
                          ha="left", va="center", zorder=3)
                c.draw_lines(bx + 70, by + (bh - c.block_height(ls, ofs)) / 2, ls, ofs)
            else:
                c.box(bx, by, col_w, bh)
                c.ax.add_patch(Circle((bx + 60, by + bh / 2), 30, facecolor=t["accent_soft"], edgecolor="none",
                                      zorder=2))
                c.ax.text(bx + 60, by + bh / 2, LETTERS[i], fontsize=19, color=t["accent"], fontweight=HEAVY,
                          ha="center", va="center", zorder=3)
                c.draw_lines(bx + 116, by + (bh - c.block_height(ls, ofs)) / 2, ls, ofs)

        c.footer("Javobni pastdagi so'rovnomada belgilang")
        return c.png(dpi)
    except Exception:
        plt.close(c.fig)
        raise


# --- formula kartasi ---------------------------------------------------------------------------

def formula_card(title: str, lines: list[str], brand: str = "", handle: str = "",
                 theme_name: str | None = None) -> bytes:
    lines = [ln for ln in lines if ln and ln.strip()][:8]
    if not lines:
        raise RenderError("Formula kartasi uchun kamida bitta qator kerak")
    c = _Canvas(theme(theme_name))
    try:
        c.header(brand, handle, "Formula")
        x0, width, top, bottom = MX + 160, W - 2 * MX - 320, TOP, BOTTOM
        t_text = safe_text(title)
        body = [safe_text(ln) for ln in lines]
        for fs in (44, 40, 36, 33, 30, 27, 24, 21, 18):
            t_lines = c.wrap(t_text, fs * 0.95, width, HEAVY)
            b_lines = [c.wrap(b, fs, width - 100) for b in body]
            t_h = c.block_height(t_lines, fs * 0.95, HEAVY)
            b_h = sum(c.block_height(b, fs) for b in b_lines) + 36 * (len(b_lines) - 1)
            if top + t_h + 56 + b_h + 120 <= bottom:
                break
        top += max(0, (bottom - top - t_h - 56 - b_h - 120) * 0.45)
        y = c.draw_lines(W / 2, top, t_lines, fs * 0.95, weight=HEAVY, ha="center") + 56
        c.box(x0, y, width, min(b_h + 120, bottom - y))
        y += 60
        for b in b_lines:
            y = c.draw_lines(W / 2, y, b, fs, ha="center") + 36
        c.footer("Saqlab qo'ying va do'stlaringizga ulashing")
        return c.png()
    except Exception:
        plt.close(c.fig)
        raise


# --- grafik ------------------------------------------------------------------------------------

_FUNCS = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "tg": np.tan, "arcsin": np.arcsin, "arccos": np.arccos,
    "arctan": np.arctan, "sqrt": np.sqrt, "log": np.log, "ln": np.log, "log10": np.log10, "lg": np.log10,
    "log2": np.log2, "exp": np.exp, "abs": np.abs, "pi": np.pi, "e": np.e,
}


def compile_expr(expr: str):
    """x ga bog'liq ifodani xavfsiz kompilyatsiya qiladi: faqat ruxsat etilgan funksiyalar."""
    s = (expr or "").strip().lower().replace("^", "**").replace("−", "-").replace("·", "*").replace("×", "*")
    s = re.sub(r"^y\s*=", "", s).strip()
    s = re.sub(r"(\d)\s*(x|\()", r"\1*\2", s)
    s = re.sub(r"\)\s*(x|\()", r")*\1", s)
    if not s or len(s) > 120 or "__" in s or not re.fullmatch(r"[0-9x+\-*/().,\s a-z_]*", s):
        raise RenderError(f"Ifoda noto'g'ri: {expr}")
    for name in re.findall(r"[a-z_][a-z0-9_]*", s):
        if name != "x" and name not in _FUNCS:
            raise RenderError(f"Ruxsat etilmagan nom: {name}")
    try:
        code = compile(s, "<ifoda>", "eval")
    except SyntaxError as e:
        raise RenderError(f"Ifoda noto'g'ri: {expr}") from e

    def f(x):
        with np.errstate(all="ignore"):
            y = eval(code, {"__builtins__": {}}, {**_FUNCS, "x": x})  # noqa: S307 (nomlar tekshirilgan)
        return np.broadcast_to(np.asarray(y, dtype=float), x.shape).copy()

    return f


def graph_card(title: str, functions: list[dict], x_min: float = -5, x_max: float = 5,
               brand: str = "", handle: str = "", theme_name: str | None = None) -> bytes:
    if not (np.isfinite(x_min) and np.isfinite(x_max)) or x_max <= x_min:
        x_min, x_max = -5.0, 5.0
    xs = np.linspace(x_min, x_max, 1600)
    curves = []
    for fn in functions[:4]:
        try:
            y = compile_expr(fn.get("expr", ""))(xs)
        except (RenderError, TypeError, ValueError, ZeroDivisionError):
            continue
        if np.isfinite(y).sum() > 20:
            curves.append((fn, y))
    if not curves:
        raise RenderError("Grafik uchun birorta ham to'g'ri ifoda yo'q")

    # Har bir egri chiziq uchun alohida chegara: tg x kabi cheksizga ketadiganlar ko'rinishni buzmasin.
    bounds = [np.percentile(y[np.isfinite(y)], [6, 94]) for _, y in curves]
    lo = min(0.0, min(b[0] for b in bounds))
    hi = max(0.0, max(b[1] for b in bounds))
    pad = (hi - lo) * 0.12 or 1
    lo, hi = lo - pad, hi + pad

    t = theme(theme_name)
    c = _Canvas(t)
    try:
        c.header(brand, handle, "Grafik")
        # Yotiq format: chapda sarlavha, o'ngda katta grafik maydoni.
        left_w = 520
        t_lines = c.wrap(safe_text(title), 34, left_w, HEAVY)[:4]
        t_h = c.block_height(t_lines, 34, HEAVY)
        c.draw_lines(MX, TOP + max(0, (BOTTOM - TOP - t_h) * 0.45), t_lines, 34, weight=HEAVY)
        bx0, by0 = MX + left_w + 60, TOP - 20
        bw, bh = W - MX - bx0, BOTTOM - by0
        c.box(bx0, by0, bw, bh)
        # o'q chegaralari (piksel) -> figura ulushlari; pastda va chapda raqamlar uchun joy
        l, r, tp, bt = bx0 + 70, bx0 + bw - 40, by0 + 40, by0 + bh - 60
        ax = c.fig.add_axes([l / W, 1 - bt / H, (r - l) / W, (bt - tp) / H])
        ax.set_facecolor(t["card"])
        ax.set_zorder(4)
        for i, (fn, y) in enumerate(curves):
            y = y.copy()
            y[(y < lo - (hi - lo)) | (y > hi + (hi - lo))] = np.nan
            jumps = np.abs(np.diff(y)) > (hi - lo) * 0.5
            y[1:][jumps] = np.nan
            label = safe_text(fn.get("label") or fn.get("expr", ""))
            ax.plot(xs, y, color=t["lines"][i % 4], linewidth=3.4, label=label, solid_capstyle="round")
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(lo, hi)
        ax.grid(True, color=t["border"], linewidth=1.1)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.spines["left"].set_position(("data", 0) if x_min < 0 < x_max else ("axes", 0))
        ax.spines["bottom"].set_position(("data", 0) if lo < 0 < hi else ("axes", 0))
        for side in ("left", "bottom"):
            ax.spines[side].set_color(t["muted"])
            ax.spines[side].set_linewidth(1.4)
        ax.tick_params(labelsize=15, colors=t["muted"], length=0, pad=6)
        leg = ax.legend(fontsize=18, loc="best", frameon=True, framealpha=0.95, facecolor=t["card"],
                        edgecolor=t["border"])
        for text in leg.get_texts():
            text.set_color(t["ink"])
        c.footer("Saqlab qo'ying va do'stlaringizga ulashing")
        return c.png()
    except Exception:
        plt.close(c.fig)
        raise
