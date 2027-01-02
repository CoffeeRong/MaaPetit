"""Variable row gaps, partial titles, and a scroll bar at the journal's right edge."""
import cv2
import numpy as np

from maapetit.agent.footprints.l2.journal import Journal
from maapetit.agent.layers.l1 import Command, Observation, Sent, TextHit
from tests.drawn_lists import Drawn

LIST = "Journal"
PROOF = {"footprints/l2/journal.py room_below": "The bottom toast is below the final cards, with room for no further row."}
NAMES = ["钓鱼的大师", "捕虫的大师", "赶海的大师", "辛勤的大师", "挖掘的大师", "万象收藏家", "露卡改造家", "疯狂络米购"]


class Book:
    stopped = False

    def __init__(self, view, long=True):
        self.view = view
        self.sy = min(1., 9 * view[0] / (16 * view[1]))
        self.rows = list(zip(NAMES, [round(y * self.sy) for y in [205, 593, 981, 1369, 1680, 2068, 2379, 2767]]))[:8 if long else 1]
        self.end = self.rows[-1][1] - round(198 * self.sy) if long else 0
        self.offset = 0
        self.commands = []
        self.where = "permanent"

    def stand(self, at):
        self.offset = round(min(self.end, max(0, at)))

    def wait(self, seconds):
        pass

    def log(self, message):
        pass

    def observe(self):
        img = np.full((720, 1280, 3), (169, 174, 128), np.uint8)
        if self.where in ("permanent", "daily"):
            x = 135 if self.where == "permanent" else 333
            cv2.rectangle(img, (x - 85, 20), (x + 85, 60), (95, 201, 238), -1)
        if self.end:
            y = round(181 * self.sy + (690 - 204 * self.sy) * self.offset / self.end)
            cv2.rectangle(img, (1229, y), (1239, y + 30), (200, 217, 194), -1)
        for _, top in self.rows:
            y = top - self.offset
            cv2.rectangle(img, (165, max(y - 45, 142)), (430, max(142, y + 220)), (192, 246, 248), -1)
        w, h = self.view
        return Observation(img, (min(1., 16 * h / (9 * w)), min(1., 9 * w / (16 * h))))

    def read(self, image, roi, **kwargs):
        def word(text, x, y):
            return TextHit(text, 1, (x - 20, y - 10, 40, 20))
        if self.where == "world":
            return [word("络米足迹", 1015, 66), word("背包", 1210, 66)] if roi[0] > 600 else []
        if self.where == "phone":
            return [word("络米足迹", 440, 258), word("奇物商城", 160, 258)] if roi[1] > 88 else []
        if roi[1] == 10:
            return [word("常驻", 135, 40), word("每日", 333, 40)]
        result = []
        for name, top in self.rows:
            y = top - self.offset
            if 145 * self.sy <= y <= 680:
                result.append(word(name, 300, y))
                if y < 460:
                    result.append(word("2026/12/01", 300, y + round(193 * self.sy)))
        if self.offset == self.end:
            result.append(word("已经到底啦", 680, 600))
        return result

    def press(self, key, **kwargs):
        self.commands.append(key)
        self.where = ("phone" if (440, 258) in self.commands else "world") if key == "menu" else "permanent"
        return Command(Sent.SENT)

    def click(self, x, y, **kwargs):
        assert (x, y) in [(135, 40), (333, 40), (440, 258), (1015, 66)]
        self.commands.append((x, y))
        self.where = "daily" if x == 333 else "permanent"
        return Command(Sent.SENT)

    def wheel(self, x, y, *, dy, ticks, basis):
        self.stand(self.offset - dy * ticks)
        return Command(Sent.SENT)

    def drag(self, start, end, **kwargs):
        assert start[0] == end[0] == 1100
        self.stand(self.offset + start[1] - end[1])
        return Command(Sent.SENT)


def draw(view, *, long):
    game = Book(view, long)
    return Drawn(Journal(game), lambda: game.offset, game.stand, game.end, rows=len(game.rows))
