import pytest

from maapetit.agent.footprints.l2.journal import Card, Journal, Word, _card
from maapetit.agent.footprints.l3.journal import FootprintMacros, _best
from maapetit.agent.layers.l3.coverage import Whole
from tests.drawn_lists.footprints import Book


@pytest.mark.parametrize("origin", ["world", "phone", "daily", "permanent"])
def test_read_only_entry_and_return(origin):
    game = Book((1920, 1080))
    game.where = origin
    game.stand(1200)
    result = FootprintMacros(Journal(game)).read_all(lambda reading: None)
    assert isinstance(result, Whole)
    assert len(result.all.cards) == 8
    assert game.where == origin
    if origin == "permanent":
        assert not game.commands


def test_claim_button_has_no_counter_and_cannot_take_an_adjacent_number():
    picture = Book((1920, 1080)).observe()
    title = Word("钓鱼的大师", 300, 210)
    words = [Word("领取", 300, 388), Word("300", 286, 422), Word("2", 371, 422), Word("18/30", 592, 388)]
    assert _card(picture, title, "FP001", words) == Card("FP001", ready=True, points=300, luca=2)
    assert _card(picture, title, "FP001", words[1:]) is None
    assert _card(picture, title, "FP001", words + [Word("52/100", 300, 390)]) is None


def test_conflicting_frames_do_not_invent_a_reading():
    one = Card("FP075", 3, 20)
    other = Card("FP075", 8, 20)
    assert _best([one, other]) is None
    assert _best([one, other, one]) == one
