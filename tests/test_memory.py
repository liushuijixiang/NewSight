"""Scene 1-3: read memory, folding, and substantive-update detection."""
from __future__ import annotations

from backend.app.fingerprint import (
    CHANGE_COSMETIC,
    CHANGE_NONE,
    CHANGE_SUBSTANTIVE,
    compare,
    fingerprint,
)
from backend.app.memory import ReadMemory
from backend.app.quality import Answer

BODY_V1 = (
    "先说结论：这次禁售对国内车企的短期冲击有限。\n"
    "依据是三点：第一，中国品牌在美国乘用车市场份额不足 1%；"
    "第二，墨西哥工厂的产能可以转向拉美和欧洲；第三，2025 年出口结构中美国占比 0.4%。"
    "参考：https://example.com/report-2025 与公司公告。"
)


def _answer(aid="a1", qid="q1", body=BODY_V1, author="某答主") -> Answer:
    return Answer(answer_id=aid, question_id=qid, title="如何看待美国禁售中国汽车",
                  excerpt=body, url=f"https://www.zhihu.com/question/{qid}/answer/{aid}",
                  author=author)


# ------------------------------------------------------------------ scene 1
def test_scene1_reading_same_answer_twice_records_once(memory: ReadMemory, db):
    a = _answer()
    first = memory.record_read(a, body=BODY_V1)
    second = memory.record_read(a, body=BODY_V1)

    assert first.is_new is True
    assert second.is_new is False
    assert second.read_count == 2          # counter increased
    rows = db.query("SELECT * FROM read_answers")
    assert len(rows) == 1                  # but exactly one record
    assert rows[0]["read_count"] == 2
    assert second.change.kind == CHANGE_NONE


def test_scene1_second_read_with_new_author_name_does_not_duplicate(memory: ReadMemory, db):
    memory.record_read(_answer(author="旧昵称"), body=BODY_V1)
    memory.record_read(_answer(author="新昵称"), body=BODY_V1)
    assert len(db.query("SELECT * FROM read_answers")) == 1


# ------------------------------------------------------------------ scene 2
def test_scene2_read_answer_without_update_is_folded(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    assert memory.should_fold("a1") is True
    assert memory.get("a1")["hidden"] == 1


def test_scene2_cosmetic_edits_do_not_resurface(memory: ReadMemory, db):
    memory.record_read(_answer(), body=BODY_V1)
    # punctuation, whitespace, an HTML wrapper, a loading placeholder and a <br>
    cosmetic = (
        "<div><p>先说结论：这次禁售对国内车企的短期冲击有限！！！</p><br/>"
        "<p>依据是三点：第一，中国品牌在美国乘用车市场份额不足 1% ；"
        "第二，墨西哥工厂的产能可以转向拉美和欧洲；第三，2025 年出口结构中美国占比 0.4%。</p>"
        "[图片]<p>参考：https://example.com/report-2025 与公司公告。</p></div>"
    )
    outcome = memory.record_read(_answer(), body=cosmetic)
    assert outcome.change.kind == CHANGE_COSMETIC
    assert memory.should_fold("a1") is True
    row = memory.get("a1")
    assert row["last_change_kind"] == CHANGE_COSMETIC
    # the raw payload hash changed, which proves we did NOT rely on it
    assert row["raw_sha256"] != row["content_sha256"]
    snaps = db.query("SELECT change_kind FROM answer_snapshots WHERE answer_id='a1'")
    assert [s["change_kind"] for s in snaps][-1] == CHANGE_COSMETIC


def test_scene2_unrelated_cosmetic_change_only_image_loading(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    with_more_images = BODY_V1.replace(
        "先说结论", "<img src='pic1.jpg'><img src='pic2.jpg'>先说结论")
    outcome = memory.record_read(_answer(), body=with_more_images)
    # markup is stripped before hashing, so this is "no meaningful edit"
    assert outcome.change.kind == CHANGE_COSMETIC
    assert outcome.change.similarity == 1.0
    assert memory.should_fold("a1") is True


# ------------------------------------------------------------------ scene 3
def test_scene3_substantive_update_resurfaces(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    updated = BODY_V1 + (
        "\n更新（12 月 4 日）：众议院以 217:198 通过修正案，新增豁免条款，"
        "允许 2027 年前已签订单继续交付。新增数据：受影响订单约 12.4 万辆，金额 38 亿美元。"
        "参见 https://example.com/amendment-text 。"
    )
    outcome = memory.record_read(_answer(), body=updated)
    assert outcome.change.kind == CHANGE_SUBSTANTIVE
    assert outcome.hidden is False
    assert memory.should_fold("a1") is False
    row = memory.get("a1")
    assert row["update_state"] == "resurfaced"
    assert row["last_change_kind"] == CHANGE_SUBSTANTIVE
    assert "差异度" in row["last_change_reason"]


def test_scene3_polling_detects_update_without_bumping_read_count(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    before = memory.get("a1")["read_count"]
    long_tail = BODY_V1 + "\n补充：我拿到了一份 2025 年 11 月的海关数据，出口美国 1.1 万辆。" * 3
    change = memory.check_update("a1", long_tail)
    assert change is not None and change.substantive
    assert memory.get("a1")["read_count"] == before
    assert memory.should_fold("a1") is False


def test_scene3_restore_and_rehide_and_forget(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    assert memory.restore("a1") is True
    assert memory.get("a1")["manually_restored"] == 1
    assert memory.should_fold("a1") is False
    memory.rehide("a1")
    assert memory.should_fold("a1") is True
    assert memory.forget("a1") is True
    assert memory.get("a1") is None


def test_scene3_clear_wipes_everything(memory: ReadMemory, db):
    memory.record_read(_answer("a1"), body=BODY_V1)
    memory.record_read(_answer("a2", body=BODY_V1 + "完全不同的一段新内容，用于验证清空。"),
                       body=BODY_V1 + "完全不同的一段新内容，用于验证清空。")
    assert memory.clear() == 2
    assert db.query("SELECT * FROM read_answers") == []
    assert db.query("SELECT * FROM answer_snapshots") == []


def test_rehide_resurfaced_answer_updates_fold_state(memory: ReadMemory):
    memory.record_read(_answer(), body=BODY_V1)
    updated = BODY_V1 + ('新增实质内容和数据。' * 30)
    assert memory.record_read(_answer(), body=updated).change.substantive
    assert not memory.should_fold('a1')
    assert memory.rehide('a1')
    assert memory.should_fold('a1')
    assert memory.get('a1')['update_state'] == 'read'


# ----------------------------------------------------------- fingerprint unit
def test_fingerprint_ignores_punctuation_and_markup():
    a = fingerprint("这是一段文字，包含标点。")
    b = fingerprint("<p>这是一段文字 包含标点</p>")
    assert a.sha256 == b.sha256


def test_fingerprint_keeps_numbers_meaning():
    a = fingerprint("受影响订单 12 万辆")
    b = fingerprint("受影响订单 21 万辆")
    assert a.sha256 != b.sha256
    # a single digit swap inside a very short excerpt is a correction, not new info
    assert compare(a, b, ratio_gate=0.08, char_gate=80).substantive is False


def test_compare_thresholds_are_configurable():
    a = fingerprint("短文本一")
    b = fingerprint("短文本二")
    strict = compare(a, b, ratio_gate=0.0, char_gate=0)
    loose = compare(a, b, ratio_gate=0.99, char_gate=9999)
    assert strict.substantive is True
    assert loose.substantive is False
