"""The conditions the core lays tracks to, as plain values: for each net its width, clearance, via, layers and what may not be exceeded, and for the
whole board what a via and a bend are worth and where nothing may go. Where they come from is not the core's business."""
from __future__ import annotations


class NetCfg:
    __slots__ = ("name", "rank", "priority", "skip", "skip_reason", "width", "clearance", "via", "drill",
                 "neck_widths", "pin_neck", "pin_via", "layers_ok", "layer_cost", "layer_dir", "via_cost", "max_vias", "vias_if_needed", "max_length",
                 "keep_short", "avoid", "corridor", "dp_partner", "dp_role", "dp_gap", "moves_key", "explicit")


class Region:
    __slots__ = ("idx", "rect", "cost", "forbid", "layers", "nets", "exc", "name")

    def applies(self, net):
        if self.exc and net in self.exc:
            return False
        return self.nets is None or net in self.nets


class Limits:
    def __init__(self):
        self.via_cost = 5.0         # mm of track a via is worth
        self.bend_cost = 0.3
        self.style = "45"
        self.direction_bias = 0.5
        self.effort = 1.0           # how much a search may look at, times its usual limit
        self.hweight = 1.15
        self.regions = []           # areas with a price, or shut
        self.nets = {}              # net -> NetCfg
        self.x = None               # further fields of the caller's: ``net(name).protect``, ``cons.lay_width``

    def net(self, name) -> NetCfg:
        return self.nets[name]
