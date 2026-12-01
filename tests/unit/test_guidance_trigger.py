"""触发引擎：正例、反例与可解释 reasons。"""
from __future__ import annotations

from services.guidance.trigger import decide


def test_chinese_frontend_question_triggers():
    decision = decide("帮我实现页面上的弹窗组件")

    assert decision.triggered
    assert decision.score >= 4
    assert any(reason.startswith("zh:") for reason in decision.reasons)


def test_react_dialog_question_triggers_with_explainable_reasons():
    decision = decide("用 React 实现一个确认弹窗", technologies=("react",))

    assert decision.triggered
    assert decision.score >= 4
    assert "tech:react" in decision.reasons
    assert "zh:弹窗" in decision.reasons
    assert decision.technologies == ("react",)


def test_backend_question_does_not_trigger():
    decision = decide("解释 PostgreSQL 索引")

    assert not decision.triggered
    assert decision.score < 4


def test_backend_path_does_not_trigger():
    decision = decide("实现一个接口", paths=("services/api/app.py",))

    assert not decision.triggered
    assert "backend_signal" in decision.reasons


def test_explicit_request_triggers():
    decision = decide("按最佳实践实现", explicit=True)

    assert decision.triggered
    assert decision.explicit
    assert "explicit_request" in decision.reasons


def test_english_words_use_word_boundaries():
    from services.guidance.trigger import _word_match

    assert not _word_match("aria", "variant analysis")  # 子串不应命中
    assert _word_match("aria", "an aria label")
