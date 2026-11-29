"""Kontent uchun rasmlar: test kartasi, formula kartasi va funksiya grafigi.

Hammasi 1080×1080 px (Instagram uchun ham mos). Formulalar matplotlib mathtext bilan
chiziladi, shuning uchun LaTeX o'rnatish shart emas.
"""
import io
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.mathtext import MathTextParser  # noqa: E402
from matplotlib.patches import Circle, FancyBboxPatch, Rectangle  # noqa: E402

plt.rcParams["mathtext.fontset"] = "dejavusans"
plt.rcParams["font.family"] = "DejaVu Sans"

W = 1080
BG = "#F4F7FB"
NAVY = "#1F3A5F"
ACCENT = "#F2A541"
INK = "#1B2430"
MUTED = "#6B7A90"
CARD = "#FFFFFF"
BORDER = "#D5DEEA"
LINE_COLORS = ["#2F6FDE", "#E0533D", "#1E9E6A", "#8A4FD8"]
LETTERS = "ABCD"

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
    """1080×1080 px rasm; koordinatalar pikselda, y pastga qarab o'sadi."""

    def __init__(self):
        self.fig = plt.figure(figsize=(W / 100, W / 100), dpi=100)
        self.fig.patch.set_facecolor(BG)
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, W)
        self.ax.set_ylim(W, 0)
        self.ax.axis("off")
        self.renderer = self.fig.canvas.get_renderer()

    def size(self, text: str, fontsize: float, weight="normal") -> tuple[float, float]:
        t = self.ax.text(0, 0, text, fontsize=fontsize, fontweight=weight)
        bb = t.get_window_extent(self.renderer)
        t.remove()
        return bb.width, bb.height

    def wrap(self, text: str, fontsize: float, max_w: float, weight="normal") -> list[str]:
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

    def block_height(self, lines, fontsize, weight="normal") -> float:
        base = fontsize * 1.39 * 1.45
        return sum(max(base, self.size(ln, fontsize, weight)[1] + fontsize * 0.6) if ln else base * 0.6
                   for ln in lines)

    def draw_lines(self, x, y, lines, fontsize, color=INK, weight="normal", ha="left") -> float:
        base = fontsize * 1.39 * 1.45
        for ln in lines:
            if not ln:
                y += base * 0.6
                continue
            h = max(base, self.size(ln, fontsize, weight)[1] + fontsize * 0.6)
            self.ax.text(x, y + h / 2, ln, fontsize=fontsize, color=color, fontweight=weight, ha=ha, va="center")
            y += h
        return y

    def box(self, x, y, w, h, face=CARD, edge=BORDER, radius=22, lw=2):
        self.ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
                                         facecolor=face, edgecolor=edge, linewidth=lw))

    def header(self, brand: str, handle: str, badge: str | None = None):
        self.ax.add_patch(Rectangle((0, 0), W, 120, facecolor=NAVY, edgecolor="none"))
        self.ax.text(70, 60, brand, fontsize=30, color="white", fontweight="bold", va="center")
        if handle:
            self.ax.text(W - 70, 60, handle, fontsize=20, color=ACCENT, va="center", ha="right")
        if badge:
            bw, _ = self.size(badge, 17, "bold")
            self.box(70, 150, bw + 44, 50, face=ACCENT, edge="none", radius=25, lw=0)
            self.ax.text(92, 175, badge, fontsize=17, color=NAVY, fontweight="bold", va="center")

    def footer(self, text: str):
        self.ax.text(W / 2, W - 48, text, fontsize=17, color=MUTED, ha="center", va="center")

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.fig.savefig(buf, format="png", dpi=100, facecolor=BG)
        plt.close(self.fig)
        return buf.getvalue()


# --- test kartasi ------------------------------------------------------------------------------

def quiz_card(question: str, options: list[str], topic: str = "", brand: str = "", handle: str = "") -> bytes:
    if len(options) != 4:
        raise RenderError("Testda 4 ta variant bo'lishi kerak")
    c = _Canvas()
    try:
        c.header(brand, handle, f"TEST · {topic}".upper() if topic else "TEST")
        q = safe_text(question)
        opts = [safe_text(o) for o in options]
        top, bottom, x0, width = 235, W - 95, 70, W - 140

        for fs in (30, 28, 26, 24, 22, 20, 18, 16):
            q_lines = c.wrap(q, fs, width - 60)
            q_h = c.block_height(q_lines, fs) + 50
            ofs = fs * 0.95
            half = (width - 30) / 2 - 100
            grid = all(c.size(o, ofs)[0] <= half for o in opts)
            col_w = (width - 30) / 2 if grid else width
            o_lines = [c.wrap(o, ofs, col_w - 110) for o in opts]
            o_hs = [max(c.block_height(ls, ofs) + 36, 84) for ls in o_lines]
            rows = [max(o_hs[0], o_hs[1]), max(o_hs[2], o_hs[3])] if grid else o_hs
            total = q_h + 30 + sum(rows) + 20 * (len(rows) - 1)
            if top + total <= bottom:
                break
        top += max(0, (bottom - top - total) * 0.4)  # qisqa savol tepaga yopishib qolmasin

        # savol
        c.box(x0, top, width, q_h)
        c.draw_lines(x0 + 30, top + 25, q_lines, fs)

        # variantlar
        y = top + q_h + 30
        for i, (ls, oh) in enumerate(zip(o_lines, o_hs)):
            if grid:
                row = i // 2
                bx = x0 + (i % 2) * (col_w + 30)
                by = y + sum(rows[:row]) + 20 * row
                bh = rows[row]
            else:
                bx, by, bh = x0, y + sum(rows[:i]) + 20 * i, rows[i]
            c.box(bx, by, col_w, bh)
            c.ax.add_patch(Circle((bx + 46, by + bh / 2), 25, facecolor=NAVY, edgecolor="none"))
            c.ax.text(bx + 46, by + bh / 2, LETTERS[i], fontsize=18, color="white", fontweight="bold",
                      ha="center", va="center")
            c.draw_lines(bx + 92, by + (bh - c.block_height(ls, ofs)) / 2, ls, ofs)

        c.footer("Avval o'zingiz yeching, javobni pastdagi so'rovnomada belgilang")
        return c.png()
    except Exception:
        plt.close(c.fig)
        raise


# --- formula kartasi ---------------------------------------------------------------------------

def formula_card(title: str, lines: list[str], brand: str = "", handle: str = "") -> bytes:
    lines = [ln for ln in lines if ln and ln.strip()][:8]
    if not lines:
        raise RenderError("Formula kartasi uchun kamida bitta qator kerak")
    c = _Canvas()
    try:
        c.header(brand, handle, "FORMULA")
        x0, width, top, bottom = 70, W - 140, 235, W - 95
        t = safe_text(title)
        body = [safe_text(ln) for ln in lines]
        for fs in (34, 31, 28, 25, 22, 19, 16):
            t_lines = c.wrap(t, fs * 0.85, width - 60, "bold")
            b_lines = [c.wrap(b, fs, width - 80) for b in body]
            t_h = c.block_height(t_lines, fs * 0.85, "bold")
            b_h = sum(c.block_height(b, fs) for b in b_lines) + 18 * (len(b_lines) - 1)
            if top + t_h + 40 + b_h + 60 <= bottom:
                break
        top += max(0, (bottom - top - t_h - 40 - b_h - 60) * 0.4)
        y = c.draw_lines(x0, top, t_lines, fs * 0.85, color=NAVY, weight="bold") + 30
        card_h = min(b_h + 60, bottom - y)
        c.box(x0, y, width, card_h)
        y += 30
        for b in b_lines:
            y = c.draw_lines(W / 2, y, b, fs, ha="center") + 18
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
               brand: str = "", handle: str = "") -> bytes:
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

    c = _Canvas()
    try:
        c.header(brand, handle, "GRAFIK")
        t_lines = c.wrap(safe_text(title), 26, W - 140, "bold")
        c.draw_lines(70, 225, t_lines[:2], 26, color=NAVY, weight="bold")
        c.box(50, 330, W - 100, W - 330 - 85)
        ax = c.fig.add_axes([0.11, 0.12, 0.83, 0.55])
        ax.set_facecolor(CARD)
        for i, (fn, y) in enumerate(curves):
            y = y.copy()
            y[(y < lo - (hi - lo)) | (y > hi + (hi - lo))] = np.nan
            jumps = np.abs(np.diff(y)) > (hi - lo) * 0.5
            y[1:][jumps] = np.nan
            label = safe_text(fn.get("label") or fn.get("expr", ""))
            ax.plot(xs, y, color=LINE_COLORS[i % 4], linewidth=3.2, label=label)
        ax.set_xlim(x_min, x_max)
        ax.set_ylim(lo, hi)
        ax.grid(True, color="#E3E9F2", linewidth=1)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.spines["left"].set_position(("data", 0) if x_min < 0 < x_max else ("axes", 0))
        ax.spines["bottom"].set_position(("data", 0) if lo < 0 < hi else ("axes", 0))
        for side in ("left", "bottom"):
            ax.spines[side].set_color(INK)
            ax.spines[side].set_linewidth(1.6)
        ax.tick_params(labelsize=14, colors=INK)
        ax.legend(fontsize=17, loc="best", frameon=True, framealpha=0.95)
        c.footer("Saqlab qo'ying va do'stlaringizga ulashing")
        return c.png()
    except Exception:
        plt.close(c.fig)
        raise
