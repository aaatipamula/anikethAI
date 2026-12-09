import random

import pytest

import util
from util import convert_to_int, get_env, random_messages


class TestConvertToInt:
    @pytest.mark.parametrize(
        "message, expected",
        [
            ("0", 0),
            ("1", 1),
            ("42", 42),
            ("  7  ", 7),
            ("1000000", 1000000),
        ],
    )
    def test_plain_integers(self, message, expected):
        assert convert_to_int(message) == expected

    @pytest.mark.parametrize(
        "message, expected",
        [
            ("2+3", 5),
            ("10-4", 6),
            ("3*4", 12),
            ("2^{10}", 1024),
            (r"\frac{10}{2}", 5),
            (r"\sqrt{16}", 4),
            ("(1+2)*3", 9),
            (r"5!", 120),
        ],
    )
    def test_latex_expressions(self, message, expected):
        assert convert_to_int(message) == expected

    def test_non_integer_results_are_truncated(self):
        assert convert_to_int("3.7") == 3
        assert convert_to_int(r"\frac{7}{2}") == 3

    @pytest.mark.parametrize(
        "message, expected",
        [
            (r"x^2\big|_{x=3}", 9),
            (r"x^2\bigg|_{x=4}", 16),
            (r"x+1|_{x=2}", 3),
            (r"x+y|_{x=2, y=5}", 7),
        ],
    )
    def test_eval_at_notation(self, message, expected):
        assert convert_to_int(message) == expected

    def test_eval_at_with_unsubstituted_variable_is_none(self):
        assert convert_to_int(r"x+y|_{x=2}") is None

    @pytest.mark.parametrize(
        "message",
        [
            "-3",
            "1-5",
            "",
            "   ",
            "abc",
            "hello world",
            r"\infty",
            "1/0",
            r"\frac{1}{0}",
            "2+",
            "{{",
        ],
    )
    def test_negative_invalid_and_infinite_are_none(self, message):
        assert convert_to_int(message) is None

    def test_evaluator_exceptions_are_swallowed(self, monkeypatch):
        def boom(_msg):
            raise RuntimeError("unexpected")

        monkeypatch.setattr(util, "_evaluate_expr", boom)
        assert convert_to_int("1") is None

    def test_timeout_returns_none(self, monkeypatch):
        import time

        monkeypatch.setattr(util, "_EVAL_TIMEOUT", 0.05)
        monkeypatch.setattr(util, "_evaluate_expr", lambda _m: time.sleep(0.5) or 1)
        assert convert_to_int("1") is None


class TestRandomMessages:
    def test_always_fires_with_probability_one(self):
        msgs = [("hello", "hi there", 1.0)]
        assert list(random_messages(msgs, "well hello friend")) == ["hi there"]

    def test_never_fires_with_probability_zero(self):
        msgs = [("hello", "hi there", 0.0)]
        assert list(random_messages(msgs, "hello")) == []

    def test_requires_trigger_in_content(self):
        msgs = [("hello", "hi there", 1.0)]
        assert list(random_messages(msgs, "goodbye")) == []

    def test_trigger_is_case_sensitive(self):
        msgs = [("hello", "hi there", 1.0)]
        assert list(random_messages(msgs, "HELLO")) == []

    def test_callable_responses_are_called(self):
        msgs = [("x", lambda: "generated", 1.0)]
        assert list(random_messages(msgs, "x")) == ["generated"]

    def test_multiple_triggers_yield_in_order(self):
        msgs = [("a", "first", 1.0), ("b", "second", 1.0), ("c", "third", 1.0)]
        assert list(random_messages(msgs, "a b")) == ["first", "second"]

    def test_probability_is_compared_against_random(self, monkeypatch):
        monkeypatch.setattr(random, "random", lambda: 0.5)
        msgs = [("x", "low", 0.4), ("x", "high", 0.6)]
        assert list(random_messages(msgs, "x")) == ["high"]

    def test_real_random_replys_are_well_formed(self):
        from consts import RANDOM_REPLYS

        for trigger, response, probability in RANDOM_REPLYS:
            assert isinstance(trigger, str) and trigger == trigger.lower()
            assert callable(response) or isinstance(response, str)
            assert 0.0 <= probability <= 1.0

    def test_callable_reply_in_consts_returns_string(self):
        from consts import KHALEDISMS, RANDOM_REPLYS

        (response,) = [r for t, r, _ in RANDOM_REPLYS if t == "believe"]
        assert response() in KHALEDISMS


class TestGetEnv:
    def test_returns_value(self, monkeypatch):
        monkeypatch.setenv("ANIKETH_TEST_VAR", "value")
        assert get_env("ANIKETH_TEST_VAR") == "value"

    def test_missing_raises(self, monkeypatch):
        monkeypatch.delenv("ANIKETH_TEST_VAR", raising=False)
        with pytest.raises(ValueError, match="ANIKETH_TEST_VAR"):
            get_env("ANIKETH_TEST_VAR")

    def test_empty_raises(self, monkeypatch):
        monkeypatch.setenv("ANIKETH_TEST_VAR", "")
        with pytest.raises(ValueError):
            get_env("ANIKETH_TEST_VAR")
