import random
from collections import Counter

import pytest
from discord.ext import commands

from gambling import (
    DECK,
    LOSE_EMOJI,
    WIN_EMOJI,
    Card,
    Rank,
    Suit,
    convert_rank,
    convert_suit,
    deal_cards,
    gambling_embed,
    gambling_error,
    get_multiplier,
    parse_raw_guess,
)


class TestModels:
    def test_deck_has_52_unique_cards(self):
        assert len(DECK) == 52
        assert len(set(DECK)) == 52
        assert Counter(c.suit for c in DECK) == {s: 13 for s in Suit}

    def test_card_equality_and_hash(self):
        assert Card(Rank.ACE, Suit.SPADES) == Card(Rank.ACE, Suit.SPADES)
        assert Card(Rank.ACE, Suit.SPADES) != Card(Rank.ACE, Suit.HEARTS)
        assert Card(Rank.ACE, Suit.SPADES) != "A of spades"
        assert len({Card(Rank.TWO, Suit.CLUBS), Card(Rank.TWO, Suit.CLUBS)}) == 1

    def test_card_predicates_and_str(self):
        c = Card(Rank.TEN, Suit.DIAMONDS)
        assert c.is_rank(Rank.TEN) and not c.is_rank(Rank.JACK)
        assert c.is_suit(Suit.DIAMONDS) and not c.is_suit(Suit.CLUBS)
        assert str(c) == "`10 of ♦️`"


class TestConverters:
    @pytest.mark.parametrize(
        "arg, suit",
        [
            ("spade", Suit.SPADES),
            ("SPADES", Suit.SPADES),
            ("♠️", Suit.SPADES),
            ("diamonds", Suit.DIAMONDS),
            ("Club", Suit.CLUBS),
            ("hearts", Suit.HEARTS),
            ("❤️", Suit.HEARTS),
            ("king", None),
            ("", None),
        ],
    )
    def test_convert_suit(self, arg, suit):
        assert convert_suit(arg) is suit

    @pytest.mark.parametrize(
        "arg, rank",
        [
            ("a", Rank.ACE),
            ("Ace", Rank.ACE),
            ("2", Rank.TWO),
            ("two", Rank.TWO),
            ("9", Rank.NINE),
            ("nine", Rank.NINE),
            ("10", Rank.TEN),
            ("J", Rank.JACK),
            ("queen", Rank.QUEEN),
            ("k", Rank.KING),
            ("1", None),
            ("11", None),
            ("spades", None),
        ],
    )
    def test_convert_rank(self, arg, rank):
        assert convert_rank(arg) is rank

    @pytest.mark.xfail(
        strict=True,
        reason='BUG: convert_rank matches `"10" | "nine"` for TEN, so "ten" is '
        "not recognised (copy-paste typo).",
    )
    def test_convert_rank_ten_word(self):
        assert convert_rank("ten") is Rank.TEN


class TestParseRawGuess:
    @pytest.mark.parametrize(
        "guess, expected",
        [
            (["king"], (Rank.KING, None, False)),
            (["hearts"], (None, Suit.HEARTS, False)),
            (["ace", "of", "spades"], (Rank.ACE, Suit.SPADES, False)),
            (["10", "♦️"], (Rank.TEN, Suit.DIAMONDS, False)),
            (["everything", "ace", "of", "spades"], (Rank.ACE, Suit.SPADES, True)),
            (["shove", "club"], (None, Suit.CLUBS, True)),
            (["ALLIN", "q"], (Rank.QUEEN, None, True)),
            (["banana"], (None, None, False)),
            ([], (None, None, False)),
        ],
    )
    def test_parses(self, guess, expected):
        assert parse_raw_guess(guess) == expected

    def test_first_rank_and_suit_win(self):
        assert parse_raw_guess(["king", "queen", "hearts", "clubs"]) == (
            Rank.KING,
            Suit.HEARTS,
            False,
        )

    def test_too_many_words(self):
        with pytest.raises(commands.BadArgument, match="a b c d e"):
            parse_raw_guess(["a", "b", "c", "d", "e"])


class TestDealAndMultiplier:
    def test_deal_cards_unique_from_deck(self):
        random.seed(1)
        cards = deal_cards(4)
        assert len(cards) == 4
        assert len(set(cards)) == 4
        assert all(c in DECK for c in cards)

    def test_deal_does_not_mutate_deck(self):
        before = list(DECK)
        deal_cards(10)
        assert DECK == before

    HAND = [
        Card(Rank.ACE, Suit.SPADES),
        Card(Rank.TWO, Suit.HEARTS),
        Card(Rank.KING, Suit.HEARTS),
        Card(Rank.FIVE, Suit.CLUBS),
    ]

    @pytest.mark.parametrize(
        "rank, suit, mult",
        [
            (Rank.ACE, Suit.SPADES, 8),
            (Rank.ACE, Suit.HEARTS, 0),  # exact card guesses need an exact match
            (Rank.KING, None, 4),
            (Rank.QUEEN, None, 0),
            (None, Suit.HEARTS, 2),
            (None, Suit.DIAMONDS, 0),
            (None, None, 0),
        ],
    )
    def test_get_multiplier(self, rank, suit, mult):
        assert get_multiplier(self.HAND, rank, suit) == mult


class TestGamblingEmbeds:
    CARDS = [Card(Rank.ACE, Suit.SPADES), Card(Rank.TWO, Suit.HEARTS)]

    def test_win(self):
        e = gambling_embed(self.CARDS, Rank.ACE, Suit.SPADES, True, 400, 900)
        fields = {f.name.split("  ")[0]: f.value for f in e.fields}
        assert fields["Cards Dealt:"] == "`A of ♠️`  `2 of ❤️`"
        assert fields["Guess:"] == "`A of ♠️`"
        assert "*400*" in fields["You Win!"]
        assert e.fields[2].name.split("  ")[1] in WIN_EMOJI
        assert e.footer.text == "Balance: 900"

    def test_loss_with_zero_balance_suggests_reload(self):
        e = gambling_embed(self.CARDS, None, Suit.CLUBS, False, 50, 0)
        assert e.fields[1].value == "`Suit: ♣️`"
        assert e.fields[2].name.startswith("You Lost")
        assert e.fields[2].name.split("  ")[1] in LOSE_EMOJI
        assert e.footer.text == "Balance: 0 (Reload with `!bank reload`)"

    def test_rank_only_guess(self):
        e = gambling_embed(self.CARDS, Rank.KING, None, False, 10, 5)
        assert e.fields[1].value == "`Rank: K`"

    def test_missing_guess_raises(self):
        with pytest.raises(ValueError):
            gambling_embed(self.CARDS, None, None, False, 1, 1)

    def test_error_embed(self):
        e = gambling_error("nope")
        assert e.description == "nope"
        assert "Gambling Error" in e.title
