"""The observations the journal reports, without the game."""
from maapetit.agent.footprints.l2.journal import Card
from maapetit.agent.footprints.l3.journal import Reading
from maapetit.agent.footprints.l4.footprint_scan import FootprintReport


def report(params, said):
    found = FootprintReport(params["session"])
    found.account_certain, found.started_at = said["account_certain"], said["started_at"]
    found.reading = Reading({row["key"]: Card(**row) for row in said["cards"]},
                            {int(k): tuple(v) for k, v in said["groups"].items()}, said["unclear"], said["whole"])
    return found
