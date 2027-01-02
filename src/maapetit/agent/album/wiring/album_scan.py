"""Registers ``maapetit.next.album_scan``."""

from __future__ import annotations

from maa.custom_action import CustomAction

from maapetit.agent.album.catalog import listed_names
from maapetit.agent.album.l2.album import AlbumVision
from maapetit.agent.album.l3.album import AlbumMacros
from maapetit.agent.album.l4.album_scan import album_scan_task
from maapetit.agent.client_config import parse_custom_param
from maapetit.agent.layers.l1 import runtime_adapter
from maapetit.agent.registration import agent_action


def assemble(context) -> AlbumMacros:
    return AlbumMacros(AlbumVision(runtime_adapter.runtime_ops(context)))


@agent_action("maapetit.next.album_scan")
class AlbumScanAction(CustomAction):
    def run(self, context, argv):
        params = parse_custom_param(argv.custom_action_param, "图鉴同步参数")
        return album_scan_task(assemble(context), params, listed=listed_names)
