"""Post yozish ko'nikmasi Claude'ga beriladi: postlar va qayta yozishda, izohlarga javobda esa yo'q."""
from agent import writer
from conftest import FakeAI


def test_post_skill_file_has_core_rules():
    s = writer.POST_SKILL
    for part in ("<b>qalin sarlavha</b>", "<blockquote expandable>", "bitta xil marker", "Imzo", "500–1100"):
        assert part in s


def test_skill_used_for_posts_and_rewrites_only():
    ai = FakeAI()
    with writer.for_brand("# Brend\n- Kanal: Test (@kanal)", subject="Matematika"):
        writer.write_post(client=ai)
        writer.rewrite("<b>Eski</b>", client=ai)
        writer.reply_comment("Rahmat", post="Post", client=ai)
    post_sys, rewrite_sys, reply_sys = ai.systems
    assert "<post_yozish_konikmasi>" in post_sys and "<post_yozish_konikmasi>" in rewrite_sys
    assert "<post_yozish_konikmasi>" not in reply_sys
    assert "Namuna matematika bo'yicha" not in post_sys


def test_non_stem_channel_gets_adaptation_note():
    ai = FakeAI()
    with writer.for_brand("# Brend", subject="Ingliz tili", stem=False):
        writer.write_post(client=ai)
    assert "Namuna matematika bo'yicha" in ai.systems[0]
