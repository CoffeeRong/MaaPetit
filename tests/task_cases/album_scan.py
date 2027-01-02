"""「同步万象收藏」: the report, filled in with what the case says was read."""

import base64
from unittest.mock import patch

from maapetit.agent.album.catalog import listed_names
from maapetit.agent.album.l2.album import ALBUM_SECTIONS
from tests.blank import blank
from maapetit.agent.album.l3.album import AlbumReading
from maapetit.agent.album.l4.album_scan import AlbumPlan, AlbumReport
from maapetit.agent.layers.l3.coverage import Part, Whole


def report(params, said):
    report, tabs = AlbumReport(AlbumPlan.parse(params), listed=listed_names), {tab.key: tab for section in ALBUM_SECTIONS for tab in section.tabs}
    assert set(tabs) == set(params["tabs"])
    for key, page in said["results"].items():
        reading = AlbumReading(page["count"], page["total"], page["names"], radiant_indices=page.get("radiant_indices", []))
        images = page.get("review_images", {})
        reading.cells = {int(i): blank(160, 180, (0, 0, 0)) for i in images}
        # Only the encoder is simulated. Selection and original index are decided by the real report.
        with patch("maapetit.agent.album.l4.album_scan.review_jpeg", side_effect=[base64.b64decode(s) for s in images.values()]):
            report.read(tabs[key], Whole(reading) if page["whole"] else Part(reading, "没读全"), "")
    for key, count in said["skipped"].items():
        report.skip(tabs[key], count, "")
    report.account_certain, report.started_at = said["account_certain"], said["started_at"]
    return report
