"""Open the journal, cover the list, keep whole-card readings and restore the original page."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from maapetit.agent.footprints.l2.journal import Card, Journal, Row
from maapetit.agent.layers.l2.closed_loop import DetectionFailed
from maapetit.agent.layers.l3.coverage import Covered, ListReader
from maapetit.agent.layers.l3.failure import MacroFailed


@dataclass(frozen=True)
class Reading:
    cards: dict[str, Card]
    groups: dict[int, tuple[int, int]]
    unclear: list[str]
    whole: bool = False


def _best(options: Sequence[Card]) -> Card | None:
    # An icon or one small digit may drop out. Compare the actual counters first;
    # never combine one card's number with another frame's reward.
    if not options:
        return None
    counts = Counter((r.current, r.target, r.stamp, r.ready) for r in options)
    best, votes = counts.most_common(1)[0]
    if votes * 2 <= len(options):
        return None
    matches = [r for r in options if (r.current, r.target, r.stamp, r.ready) == best]
    return max(matches, key=lambda r: (matches.count(r), r.luca is not None, r.points is not None))


class FootprintMacros:
    def __init__(self, journal: Journal):
        self.journal, self.task = journal, journal.task

    def _open(self) -> tuple[str, ListReader[Row]]:
        origin, attempts = "", 0
        for _ in range(18):
            seen = self.journal.look()
            page, point = self.journal.locate(seen)
            if page == "loading" or (page == "phone" and not point):
                continue
            origin = origin or page
            if page == "permanent":
                try:
                    return origin, ListReader(self.journal, self.journal.settle().latest, "常驻足迹")
                except DetectionFailed:
                    continue  # tab and track appear before content
            if attempts >= 5:
                break
            key = None
            if page == "world":
                if attempts == 0:
                    key = "footprints"
                elif attempts > 1 or not point:
                    key = "phone"
            command = self.journal.enter(seen, point, key)
            if not command.stale:
                attempts += 1
        raise DetectionFailed("常驻足迹没有打开，请在主界面、手机或常驻足迹页重试。")

    def read_all(self, each: Callable[[Reading], None]) -> Covered[Reading]:
        book = self.journal
        origin = ""
        found: dict[str, list[Card]] = {}

        def snapshot(whole: bool = False) -> Reading:
            cards = {key: best for key, views in found.items() if (best := _best(views))}
            return Reading(cards, dict(book.groups), sorted(found.keys() - cards.keys()), whole)

        try:
            origin, reader = self._open()
            for _ in reader.pages():
                changed = False
                for row in reader.page:
                    for key in row.names:
                        found.setdefault(key, [])
                    for card in row.cards:
                        views = found[card.key]
                        changed |= not views or card not in views
                        views.append(card)
                if changed:
                    each(snapshot())
            return reader.of(snapshot(reader.walked.missing is None))
        except DetectionFailed as error:
            raise MacroFailed(str(error)) from error
        finally:
            if origin:
                book.leave(origin)
