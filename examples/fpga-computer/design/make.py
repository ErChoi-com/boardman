"""make.py DIRECTORY step...: the whole board through boardman's own tools, as a client calls them.

    schematic   design_from_netlist: netlist.py and intent.json drawn on seven sheets
    place       stackup, rules, outline; the parts whose place is a decision, then boardman's auto_place block by block
    rules       planes, the 1.2 V island, the pairs' and buses' rules
    route       the six pairs on the empty board, then all the rest (one to two hours)
    copper      areas round the converters, ground vias
    finish      labels, bodies for the parts KiCad has none for, DRC and the order files

Run it with boardman's Python (its folder on PYTHONPATH). Nothing is sent anywhere."""
import json
import sys
from pathlib import Path

import netlist
from tools import t

HERE, NAME = Path(__file__).parent, "fpga_computer"


# ----------------------------------------------------------------------------- where things are
W, H = 72, 50                       # mm
X0 = Y0 = 100                       # its top left corner on KiCad's sheet
pre = lambda i, h, e, m: dict(index=i, thickness_mm=h, epsilon_r=e, type="prepreg", material=m)
core = lambda i, h: dict(index=i, thickness_mm=h, epsilon_r=4.6, type="core", material="FR4")
# signal / ground / signal / 3.3 V / ground / signal / ground / signal. The outer dielectrics set the pairs' impedance (3313
# prepreg, 0.0994 mm); all figures are from memory of JLCPCB's eight-layer 1.6 mm stackup and have to be compared with its page
JLC8 = dict(copper_layers=8, copper_thickness_mm=[0.035] + [0.0152] * 6 + [0.035], copper_finish="ENIG",
            dielectrics=[pre(1, 0.0994, 4.1, "3313"), core(2, 0.3), pre(3, 0.1088, 4.16, "2116"), core(4, 0.3), pre(5, 0.1088, 4.16, "2116"),
                         core(6, 0.3), pre(7, 0.0994, 4.1, "3313")])
AT = {  # ref: x, y, rotation
    'J4': (W - 3.5, 10.5, 90), 'U14': (60.9, 7.0, 0), 'U15': (60.9, 10.05, 0), 'U9': (53, 9.25, 90),
    'J5': (W - 7.6, 33.6, 90), 'U11': (48.4, 33, 0), 'D7': (53.3, 34.1, 0), 'U10': (58.4, 20.5, 0), 'C64': (61.06, 15.6, 180), 'C66': (62.86, 23.7, 90),
    'U6': (38, 24.5, 0), 'U8': (22.5, 26, 0), 'J1': (3.65, 10.7, -90), 'J7': (22.5, 6.6, 180), 'J6': (37.6, H - 6, 180),
    'U5': (20.0, 42.0, 0), 'U7': (47.4, 21.6, 90), 'Y1': (41.5, 32.4, 0), 'U13': (48.4, 43.8, 0),
    'C74': (62.4, 46.9, 0), 'U12': (55.3, 47.0, 0),
    'H1': (2.7, 2.7, 0), 'H2': (2.7, H - 2.7, 0), 'H3': (W - 2.7, H - 2.7, 0), 'H4': (42.8, 2.7, 0),
    'SW1': (7.65, 47.6, 0), 'SW2': (12.65, 47.6, 0), 'SW3': (7.65, 43.5, 0), 'SW4': (12.65, 43.5, 0), 'J3': (35.2, 4.6, 0), 'J2': (28.1, 46.6, 0), 'D3': (27, 39, 0), 'R17': (27, 40.3, 0),
    'C44': (44.0, 18.4, 90), 'C45': (39.1, 32.4, 90),
    # the USB chip's crystal at its pins; the audio chip's charge pump and supply capacitors along its sides
    'Y2': (48.9, 28.2, 0), 'C67': (46.1, 28.3, 90), 'C68': (51.7, 28.3, 90),
    'C75': (43.9, 40.2, 90), 'C80': (43.9, 42.2, 90), 'C81': (43.9, 44.2, 90), 'C76': (43.9, 46.2, 90),
    'C77': (52.9, 40.6, 90), 'C82': (52.9, 42.6, 90), 'C78': (54.0, 42.6, 90),
}
# the two bucks alike, as TI's layout has them: input capacitor at VIN, coil at SW, output beside the coil, feedback on the far side
STAGE = {'U': (0, 0, 0), 'Cin': (0.15, 2.6, 180), 'L': (-4.0, 1.0, 180), 'Co': (-5.4, 4.4, -90), 'Co2': (-3.35, 4.4, -90),
         'Rt': (0.2, -2.6, 0), 'Rb': (3.0, -0.95, 0), 'Cf': (0.2, -3.6, 0), 'Ren': (-3.0, -1.4, 180)}
for (cx, cy), parts in (((11.2, 21.6), dict(U='U2', Cin='C5', L='L1', Co='C6', Rt='R3', Rb='R4', Cf='C8', Ren='R5')),
                        ((11.2, 31.4), dict(U='U3', Cin='C9', L='L2', Co='C10', Co2='C11', Rt='R6', Rb='R7', Cf='C12', Ren='R8'))):
    AT.update({r: (cx + STAGE[k][0], cy + STAGE[k][1], STAGE[k][2]) for k, r in parts.items()})

# under the FPGA and the SDRAM, on the bottom: each capacitor by the ball or pin it serves
FX, FY = AT['U6'][:2]; SX, SY = AT['U8'][:2]; VX, VY = AT['U9'][:2]
BOTTOM = {
    'C24': (FX - 2.2, FY - 2.9, 0), 'C29': (FX, FY - 2.9, 0), 'C25': (FX + 2.2, FY - 2.9, 0),
    'C26': (FX - 2.2, FY + 2.9, 0), 'C30': (FX, FY + 2.9, 0), 'C27': (FX + 2.2, FY + 2.9, 0),
    'C31': (FX - 3.6, FY - 0.9, 90), 'C32': (FX - 3.6, FY + 1.1, 90), 'C28': (FX + 3.4, FY, 90),
    'C33': (FX + 3.4, FY - 4.4, 0), 'C34': (FX + 4.6, FY + 4.6, 90),
    'R19': (FX - 3.2, FY - 4.6, 0), 'C43': (FX - 1, FY - 4.6, 0), 'C41': (FX + 1, FY - 4.6, 0),
    'R18': (FX - 3.2, FY + 4.6, 0), 'C42': (FX - 1, FY + 4.6, 0), 'C40': (FX + 1, FY + 4.6, 0),
    'C38': (FX - 2.5, FY - 6.4, 0), 'C39': (FX + 0.5, FY - 6.4, 0), 'C36': (FX - 2.5, FY + 6.4, 0), 'C37': (FX + 1, FY + 6.4, 0),
    'C46': (SX - 4.0, SY - 10.0, 90), 'C47': (SX - 4.0, SY - 7.9, 90), 'C48': (SX - 4.0, SY - 4, 90), 'C49': (SX - 4.0, SY, 90),
    'C54': (VX - 3.8, VY + 7.2, 0), 'C55': (VX + 1.8, VY + 7.2, 0), 'C61': (VX - 1.0, VY + 7.4, 0), 'C56': (VX + 3.8, VY - 7.2, 0),
    'C57': (VX + 6.8, VY + 0.9, 90), 'C58': (VX + 6.8, VY - 2.2, 90), 'C59': (VX + 6.8, VY + 3.6, 90), 'C62': (VX + 7.0, VY - 5.0, 90),
    'C63': (VX + 5.0, VY + 6.6, 0), 'FB1': (VX - 3.0, VY + 9.2, 0), 'R52': (VX - 0.4, VY + 9.2, 0), 'R53': (VX + 10.05, VY - 2.4, 90), 'R54': (VX + 7.6, VY + 8.6, 0), 'FB2': (VX + 9.0, VY - 5.0, 90), 'FB3': (VX + 5.0, VY + 8.6, 0),
    'C86': (18.2, 10.4, 0), 'C85': (21.6, 10.4, 0), 'R48': (28.0, 10.4, 90),
    **{f'R{43 + i}': (24.2 + (i % 2) * 2.0, 5.0 + (i // 2) * 1.2, 0) for i in range(5)},
    'C72': (47.7, 29.9, 0), 'R35': (50.8, 30.2, 90), 'R37': (45.8, 30.4, 90), 'C70': (51.8, 32.2, 90), 'C69': (51.8, 34.3, 90),
    'C71': (48.2, 36.3, 0), 'R36': (54.0, 30.6, 90), 'C79': (47.0, 39.4, 0),
    'R40': (43.0, 42.6, 90), 'R41': (44.2, 42.6, 90), 'C83': (43.0, 44.8, 90), 'C84': (44.2, 44.8, 90),
    # the microcontroller's own, behind its pins
    'C15': (15.2, 39.3, 90), 'C21': (15.2, 41.3, 90), 'C20': (15.2, 43.2, 90), 'C23': (15.2, 45.1, 90), 'R12': (15.2, 47.0, 90),
    'R14': (13.9, 39.3, 90), 'R10': (13.9, 41.3, 90), 'C22': (13.9, 43.2, 90), 'R11': (13.9, 45.1, 90), 'R13': (13.9, 47.0, 90),
    'R15': (12.6, 39.3, 90), 'C16': (18.2, 38.9, 0), 'R16': (20.4, 37.7, 0), 'C18': (24.6, 39.4, 90), 'C19': (25.9, 39.4, 90),
    'C17': (22.4, 46.6, 0), 'C60': (20.3, 46.6, 0), 'R50': (20.3, 47.7, 0), 'R51': (18.2, 47.7, 0),
    'C50': (SX - 4.0, SY + 10.0, 90), 'C51': (SX + 4.0, SY - 1.6, 90), 'C52': (SX + 4.0, SY - 6.4, 90), 'C53': (SX + 4.0, SY + 6, 90),
}

# the rest by boardman, a block at a time, each inside its own part of the board
AREAS = [('/power/SW_3V3', [(7.4, 21.9), (10.75, 21.9), (10.75, 23.3), (7.4, 23.3)]), ('/power/SW_1V2', [(7.4, 31.7), (10.75, 31.7), (10.75, 33.1), (7.4, 33.1)]),
         ('+3V3', [(4.9, 21.6), (7.2, 21.6), (7.2, 25.8), (4.9, 25.8)]),
         ('+1V2', [(4.9, 31.4), (7.2, 31.4), (7.2, 33.5), (9.5, 33.5), (9.5, 35.75), (4.9, 35.75)]),
         ('+5V', [(11.6, 21.9), (13.0, 21.9), (13.0, 24.9), (11.6, 24.9)]), ('+5V', [(11.6, 31.7), (13.0, 31.7), (13.0, 34.7), (11.6, 34.7)]),
         ('GND', [(4.6, 20.75), (13.4, 20.75), (13.4, 38), (4.6, 38)])]
# from those areas to the planes: more vias than the current asks for, so that no supply hangs on a single one
DOWN = {'+1V2': [(7.1, 32.0), (7.1, 32.75), (7.05, 33.5), (5.1, 31.9), (5.1, 32.8), (9.0, 34.3), (5.9, 35.65)], '+3V3': [(6.3, 23.95), (6.95, 25.2), (5.1, 23.3)]}


def refs(s):
    out = []
    for w in s.split():
        a, _, b = w.partition('-')
        out += [a] if not b else [a[0] + str(i) for i in range(int(a[1:]), int(b) + 1)]
    return out
BLOCK = {
    'power': ((0.5, 0.5, 15.4, 41), "F1 D1 D2 R1-2 C1-4 C13-14 U1 U4 R9"),
    'usb_power': ((52, 41.5, 71.5, 49.5), "C73 R38 R39"),
    'video': ((43.5, 0.5, 63, 27), "C65 R31-33 R49"),
    'fpga': ((29.5, 11.5, 50.5, 36), "R20-25 C35 R29 R30 R34"),
    'pulls': ((40, 34, 57, 49.5), "R42"),
    'lights': ((29.5, 0.5, 46, 14), "D4-6 R26-28"),
}


# ----------------------------------------------------------------------------- the steps
def schematic():
    t('create', project={'directory': str(DIR), 'name': NAME})
    pins = "CEC_A SCL_A SDA_A HPD_A LS_OE GND CEC_B SCL_B SDA_B HPD_B VCC5V CT_HPD 5V_OUT GND CLK- CLK+ D0- D0+ GND D1- D1+ D2- D2+ VCCA".split()
    types = {"GND": "power_in", "VCC5V": "power_in", "VCCA": "power_in", "5V_OUT": "power_out", "HPD_A": "output", "LS_OE": "input", "CT_HPD": "input", "HPD_B": "input"}
    kind = lambda n: types.get(n) or ("passive" if n[0] in "DC" and n[-1] in "+-" else "bidirectional")
    t('create', symbol={'project': str(DIR), 'name': 'TPD12S016PW', 'footprint': 'Package_SO:TSSOP-24_4.4x7.8mm_P0.65mm',
                        'datasheet': 'https://www.ti.com/lit/ds/symlink/tpd12s016.pdf', 'description': 'HDMI companion: ESD, DDC/CEC/HPD level shift, 5 V switch',
                        'pins': [{"number": str(i + 1), "name": n, "type": kind(n), "side": "bottom" if n == "GND" else "left" if i < 12 else "right"} for i, n in enumerate(pins)]})
    print(t('design_from_netlist', directory=str(DIR), name=NAME, netlist=netlist.netlist(json.loads((HERE / "pins.json").read_text())))[:2000])


def place():
    (DIR / "intent.json").write_text((HERE / "intent.json").read_text())
    t('set', stackup={'board_path': B, **JLC8})
    t('set', design_rules={'board_path': B, 'preset': 'jlcpcb', 'min_clearance_mm': 0.09, 'min_track_width_mm': 0.1, 'min_through_hole_mm': 0.2,
                           'min_via_diameter_mm': 0.45, 'min_via_annular_width_mm': 0.1, 'min_hole_to_hole_mm': 0.25})
    t('set', net_class={'board_path': B, 'name': 'Default', 'track_width_mm': 0.1, 'clearance_mm': 0.1, 'via_diameter_mm': 0.45, 'via_drill_mm': 0.2})
    t('set', board_shape={'board_path': B, 'shape': 'rect', 'x_mm': X0, 'y_mm': Y0, 'width_mm': W, 'height_mm': H, 'corner_radius_mm': 2})
    at = lambda r, x, y, a: {'ref': r, 'x_mm': X0 + x, 'y_mm': Y0 + y, 'rotation_deg': a}
    lock = lambda which: t('set', items_locked={'board_path': B, 'locked': True, 'refs': list(which)})
    t('move', footprints={'board_path': B, 'moves': [at(r, *w) for r, w in AT.items()]})
    lock(AT)
    t('pcb_apply', board_path=B, ops=[o for r, w in BOTTOM.items() for o in ({'op': 'set_footprint_side', 'ref': r, 'side': 'bottom'}, {'op': 'move', **at(r, *w)})])
    lock(BOTTOM)
    for r, names in BLOCK.values():
        rect = [X0 + r[0], Y0 + r[1], X0 + r[2], Y0 + r[3]]
        t('auto_place', board_path=B, refs=refs(names), constraints={'regions': {q: rect for q in refs(names)}}, effort=0.5, grid_mm=0.25)
        lock(refs(names))


def rules():
    zone = lambda **k: t('add', zone={'board_path': B, 'fill': False, **k})
    for net, layer in (('GND', 'In1.Cu'), ('+3V3', 'In3.Cu'), ('GND', 'In4.Cu'), ('GND', 'In6.Cu')):
        zone(net=net, layer=layer, clearance_mm=0.1, min_width_mm=0.1)
    # +1V2: from the buck's output capacitors along the bottom edge of the SDRAM to under the FPGA, in the lower ground plane
    # (the 3.3 V plane has to stay whole there: 3.3 V balls stand between the 1.2 V ones)
    x, y = X0, Y0
    zone(net='+1V2', layer='In4.Cu', polygon_mm=[[x + 4.6, y + 31.2], [x + 9.8, y + 31.2], [x + 9.8, y + 35.4], [x + 33.4, y + 35.4], [x + 33.4, y + 17.4], [x + 40.9, y + 17.4], [x + 40.9, y + 38], [x + 4.6, y + 38]],
      clearance_mm=0.11, min_width_mm=0.1, priority=5)
    # HDMI: 0.16 wide 0.34 apart is 100 ohm at the 0.5 mm pitch of the chip's, the ESD part's and the connector's pads, so each
    # pair runs straight, but for the last bit to the connector's outer rows. USB: 0.2 wide is 93 ohm alone and 87 ohm 0.25 apart
    # (USB allows 90 +/- 15 %), so the halves may part; 3.8 mm is 1 % of a bit.
    for a, b, w, g, skew, tol, apart in [(f'/video/HDMI_{h}+', f'/video/HDMI_{h}-', 0.16, 0.34, 0.5, 0.05, 1.2) for h in ('D2', 'D1', 'D0', 'CK')] + \
            [('USB_D+', 'USB_D-', 0.2, 0.25, 10, 0.1, 4), ('/usb_host/HOST_D+', '/usb_host/HOST_D-', 0.2, 0.25, 3.8, 0.1, 4)]:
        t('set', diff_pair={'board_path': B, 'p_net': a, 'n_net': b, 'width_mm': w, 'gap_mm': g, 'max_skew_mm': skew, 'gap_tolerance_mm': tol, 'gap_max_mm': apart})
    # how far apart the lines of a bus may be: 30 mm is 0.2 ns, against 0.8 ns of hold (SDRAM), 1.3 ns (TFP410), ULPI's 1.5 ns
    for name, nets, longest, skew in (('sdram_data', ['SD_DQ*', 'SD_DQM*'], 60, 30), ('sdram_control', ['SD_A*', 'SD_BA*', 'SD_RAS', 'SD_CAS', 'SD_WE', 'SD_CS'], 60, 30),
                                      ('dvi_bus', ['DVI_D?', 'DVI_D??', 'DVI_HS', 'DVI_VS'], 60, 30), ('ulpi_bus', ['ULPI_D?', 'ULPI_DIR', 'ULPI_NXT', 'ULPI_STP'], 60, 30)):
        t('add', length_rule={'board_path': B, 'name': name, 'nets': nets, 'max_mm': longest, 'max_skew_mm': skew})


def route():
    for net, places in DOWN.items():
        for x, y in places:
            t('add', via={'board_path': B, 'x_mm': X0 + x, 'y_mm': Y0 + y, 'net': net, 'size_mm': 0.45, 'drill_mm': 0.2})
    # the ground of the protection chip between the first two HDMI pairs: there is one place for its via
    t('add', via={'board_path': B, 'x_mm': X0 + 61.865, 'y_mm': Y0 + 7, 'net': 'GND', 'size_mm': 0.45, 'drill_mm': 0.2})
    t('add', track={'board_path': B, 'points_mm': [[X0 + 60.515, Y0 + 7], [X0 + 61.865, Y0 + 7]], 'layer': 'F.Cu', 'width_mm': 0.15, 'net': 'GND'})
    layers = ['F.Cu', 'In2.Cu', 'In5.Cu', 'B.Cu']
    t('route', board={'board_path': B, 'nets': ['/video/HDMI_D*', '/video/HDMI_CK*', 'USB_D?', '/usb_host/HOST_D?'], 'pour_vias': False, 'plan': {'global': {'time_budget_s': 60, 'layers': layers}}})
    # what a supply's voltage loss asks for (the port's 0.5 A over 20 mm) or its current; a PLL's filter carries next to none
    widths = {'+5V': 0.5, '/power/VBUS_IN': 0.5, '/usb_host/VBUS_HOST': 0.3, '+3V3': 0.25, '/power/SW_3V3': 0.25}
    plan = {'global': {'time_budget_s': 3600, 'layers': layers},
            'nets': {**{n: {'width': w, 'layers': ['F.Cu', 'B.Cu']} for n, w in widths.items()},
                     **{f'/fpga/{n}PLL{k}': {'width': 0.1} for n in ('VCC', 'GND') for k in '01'}}}
    print(t('route', board={'board_path': B, 'plan': plan})[:3000])
    for _ in range(4):          # while something is open: on from there, with what is laid movable
        if not json.loads(t('run_drc', board_path=B)).get('unconnected'):
            break
        print(t('route', board={'board_path': B, 'plan': plan, 'ripup': 'move'})[:300])


def copper():
    """Areas round the two converters, short and wide as the TLV62569's datasheet asks, and more ground vias."""
    for net, corners in AREAS:
        t('add', zone={'board_path': B, 'net': net, 'layer': 'F.Cu', 'polygon_mm': [[X0 + x, Y0 + y] for x, y in corners],
                       'fill': False, 'clearance_mm': 0.15, 'min_width_mm': 0.2, 'priority': 1 if net == 'GND' else 5})
    for net in dict(AREAS):         # with no spokes: they are there for the current
        t('edit_zone', board_path=B, net=net, layer='F.Cu', all_matching=True, pad_connection='solid')
    t('fill_zones', board_path=B)
    t('add', stitching_vias={'board_path': B, 'net': 'GND', 'pitch_mm': 1.5, 'margin_mm': 1.0, 'via_mm': 0.45, 'drill_mm': 0.2})
    t('fill_zones', board_path=B)


def body(ref, *parts):
    t('create', **{'3d_model': {'board_path': B, 'ref': ref, 'parts': [dict(shape='box', size_mm=list(s), at_mm=list(a), color=c) for s, a, c in parts]}})


def finish():
    t('sync_pcb_from_schematic', schematic_path=str(DIR / f"{NAME}.kicad_sch"))
    t('tidy', silkscreen={'board_path': B})
    # KiCad's library has no body for these five
    body('F1', ((4.5, 3.2, 1.0), (0, 0, 0), 'green'))
    body('J1', ((8.94, 7.3, 3.26), (0, 0.9, 0), 'silver'))
    body('J6', ((6, 14.5, 5), (0, 1.25, 0), 'black'), ((5, 2.5, 4.6), (0, -7.25, 0), 'black'))
    body('U5', ((7, 7, 0.85), (0, 0, 0), 'black'))
    body('U9', ((10, 10, 1.0), (0, 0, 0.1), 'black'), ((12, 7.8, 0.2), (0, 0, 0), 'silver'), ((7.8, 12, 0.2), (0, 0, 0), 'silver'))
    for name, view in (('top', dict(side='top', zoom=1.3)), ('bottom', dict(side='bottom', zoom=1.3)),
                       ('angle', dict(side='top', rotate='-40,0,30', perspective=True, floor=True, zoom=1.15))):
        t('render', **{'3d': dict(board_path=B, output=str(DIR / f"board-3d-{name}.png"), width=2000, height=1400, background='opaque', quality='high', **view)})
    print(t('fab_package', board_path=B, fab='jlcpcb', assembly=True)[:3000])


DIR = Path(sys.argv[1]).resolve()
B = str(DIR / f"{NAME}.kicad_pcb")
for step in sys.argv[2:]:
    {'schematic': schematic, 'place': place, 'rules': rules, 'route': route, 'copper': copper, 'finish': finish}[step]()
