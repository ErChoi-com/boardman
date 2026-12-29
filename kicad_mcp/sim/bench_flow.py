"""Rows without holes: elements go side by side until a row is full, then all of a row get one height and share its width.

page() is the first arrangement: the board with its controls under it on the left, what the program does on the right,
both ending on the same row, then what is read at length across the page. narrow() is the same on a phone.
An item here is {"e": anything, "w", "h": the size it likes, "least": the fewest columns, "grows": more height shows more,
"level": which of the board's heights it is at, from the top, "x": how far from its left, "least_h": the fewest rows;
"alone": the board itself}.
"""
from __future__ import annotations

import math

HALF = 12                               # columns of the page's left side: two, three or four things fit beside one another
IN_VIEW = 13                            # rows that a usual window shows above the strip at its bottom
BOARD_LEAST = 6                         # rows a board keeps when there is much under it
MOST_WIDER = 2                          # times the width it likes, for a thing in a row right across the page
FEWEST_TOUCH = 2                        # columns of a phone's page nothing goes below


def rows(items: list[dict], width: int, each: float = .03) -> list[list[dict]]:
    """The items in their order, broken into rows: full ones of things of like height are the good ones.
    each: what one more row costs of things that show more when higher; below nothing they get rows of their own."""
    best = [(0.0, 0)] + [(math.inf, 0)] * len(items)
    for end in range(1, len(items) + 1):
        for start in range(end):
            row = items[start:end]
            if sum(min(i["least"], width) for i in row) > width:
                continue
            free, high = (width - sum(i["w"] for i in row)) / width, max(i["h"] for i in row)
            cost = best[start][0] + free * free * (3 if free < 0 else 1) + .4 * (1 - min(i["h"] for i in row) / high) + (each if all(i["grows"] for i in row) else .03)
            # what lies side by side on the board stays so: neither two heights in one row, nor one height in two
            cost += .3 * (len({i.get("level") for i in row}) - 1 + (start > 0 and row[0].get("level") is not None and row[0]["level"] == items[start - 1].get("level")))
            if cost < best[end][0]:
                best[end] = (cost, start)
    out, end = [], len(items)
    while end:
        out.insert(0, items[best[end][1]:end])
        end = best[end][1]
    return out


def _shares(row: list[dict], width: int) -> list[int]:
    """The row's width shared out in whole columns, by what each likes; a few small things across the page stay small."""
    have = [min(i["least"], width) for i in row]
    while sum(have) < width:
        can = [k for k, i in enumerate(row) if width <= HALF or have[k] < MOST_WIDER * i["w"]]
        if not can:
            break
        k = min(can, key=lambda k: ((have[k] + .5) / row[k]["w"], k))
        have[k] += 1
    return have


def _high(row: list[dict]) -> int:
    return max(i["h"] for i in row)


def _stretch(high: list[int], lines: list[list[dict]], extra: int) -> list[int]:
    """`extra` more rows of the grid, to the lines that show more when they are higher; to all if none does."""
    can = [k for k, row in enumerate(lines) if any(i["grows"] for i in row)] or list(range(len(lines)))
    high, was = list(high), list(high)
    for _ in range(extra):
        k = min(can, key=lambda k: ((high[k] + 1) / was[k], k))
        high[k] += 1
    return high


def _put(lines: list[list[dict]], high: list[int], x: int, y: int, width: int) -> list[tuple]:
    out = []
    for row, h in zip(lines, high):
        at = x
        for i, w in zip(row, _shares(row, width)):
            out.append((i["e"], [at, y, w, h]))
            at += w
        y += h
    return out


def _tall(lines: list[list[dict]]) -> int:
    return sum(map(_high, lines))


def _side(items: list[dict], tall: int | None = None) -> list[list[dict]]:
    """One side's rows; given how tall the other side is, broken so that this one comes out nearest to that."""
    top, rest = [[i] for i in items if i.get("alone")], [i for i in items if not i.get("alone")]
    ways = [_in_view(top + rows(rest, HALF, each)) for each in ((.03,) if tall is None else (.03, -.3, -1))]
    return min(ways, key=lambda lines: abs(_tall(lines) - (tall or 0)))


def _in_view(lines: list[list[dict]]) -> list[list[dict]]:
    """While the side is higher than a window, the board gets lower, then two rows become one, lying from left to right as on the board."""
    lines = list(lines)
    if len(lines) > 1 and lines[0][0].get("alone") and _tall(lines) > IN_VIEW:
        board = lines[0][0]
        lines[0] = [{**board, "h": max(min(board["h"], BOARD_LEAST), board["h"] - _tall(lines) + IN_VIEW)}]
    while _tall(lines) > IN_VIEW:
        ways = []
        for k in range(len(lines) - 1):
            two = sorted(lines[k] + lines[k + 1], key=lambda i: i.get("x") or 0)
            if any(i.get("alone") or not i.get("least_h") for i in two) or sum(i["least"] for i in two) > HALF:
                continue
            one = [{**i, "h": max(i["least_h"], min(i["h"], w + 1))} for i, w in zip(two, _shares(two, HALF))]
            ways.append((_high(one) - _high(lines[k]) - _high(lines[k + 1]), k, one))
        if not ways or min(w[0] for w in ways) >= 0:
            break
        _, k, one = min(ways, key=lambda w: w[:2])
        lines[k:k + 2] = [one]
    return lines


def _apart(a: list[list[dict]], b: list[list[dict]]) -> int:
    """How far from ending together, twice as bad when the shorter side has nothing that a greater height is good for."""
    low = min(a, b, key=_tall)
    return abs(_tall(a) - _tall(b)) * (1 if any(i["grows"] for row in low for i in row) else 2)


def page(left: list[dict], right: list[dict], below: list[list[dict]]) -> list[tuple]:
    """[(element, [column, row, columns, rows])]. `below`: lists of items, each going across the page under the one before."""
    if not right:                       # nothing to look at: the controls go beside the board
        left, right = [i for i in left if i.get("alone")], [i for i in left if not i.get("alone")]
    out, y = [], 0
    if left and right:
        # a side may end early and the rest of it go across the page: the controls all together, the displays anywhere
        full, ways = _side(left), []
        for a in {1 if left[0].get("alone") else len(full), len(full)}:
            l = full[:a]
            r = _side(right, _tall(l))
            for b in range(1, len(r) + 1):
                ways.append((_apart(l, r[:b]) + (a < len(full)) + (b < len(r)), -a, -b, l, r[:b], full[a:], r[b:]))
        if left[0].get("alone") and len(full) > 1:      # few of each: the controls find room beside the board, under the displays
            both = _side(right) + full[1:]
            ways.append((_apart(full[:1], both) + .5, 0, 0, full[:1], both, [], []))
        *_, l, r, more, rest = min(ways, key=lambda w: w[:3])
        below = [*([i for row in lines for i in row] for lines in (more, rest)), *below]
        y = max(_tall(l), _tall(r))
        for s, x in zip((l, r), (0, HALF)):
            high = [_high(row) for row in s]
            out += _put(s, _stretch(high, s, y - sum(high)), x, 0, HALF)
    else:
        below = [left or right, *below]
    for items in below:
        lines = rows(items, 2 * HALF)
        high = [_high(row) for row in lines]
        out += _put(lines, high, 0, y, 2 * HALF)
        y += sum(high)
    return out


# ----------------------------------------------------------------------------- a phone
def _bands(elements: list[dict]) -> list[list[dict]]:
    """The elements between lines that go right across the page without crossing one."""
    out, end = [], -1
    for e in sorted(elements, key=lambda e: (e["at"][1], e["at"][0])):
        if e["at"][1] >= end:
            out.append([])
        out[-1].append(e)
        end = max(end, e["at"][1] + e["at"][3])
    return out


def narrow(elements: list[dict], kinds: dict, width: int) -> dict:
    """{id: place} on a phone: in each band the board, the small displays, the controls under the thumbs, then the rest."""
    def item(e: dict) -> dict:
        k, (_, _, w, h) = kinds.get(e["kind"]) or {"least": [2, 2], "size": [4, 3]}, e["at"]
        board = e["kind"] == "board"
        w = width if board or w > 8 else max(FEWEST_TOUCH, min(k["least"][0], width), round(w * width / HALF))
        if rank(e) == 1:
            h = min(h, 3)
        return {"e": e["id"], "w": w, "h": max(k["least"][1], math.ceil(e["at"][3] * width * .84 / e["at"][2]) if board else h),
                "least": width if board else min(k["least"][0], w), "grows": False}

    def rank(e: dict) -> int:
        k = kinds.get(e["kind"]) or {"group": "", "size": [9, 9]}
        return 0 if e["kind"] == "board" else 2 if k["group"] == "Inputs" else 1 if k["size"][0] <= 5 and k["size"][1] <= 4 else 3
    out, y = {}, 0
    for band in _bands(elements):
        band.sort(key=lambda e: (rank(e), rank(e) == 2 and (kinds.get(e["kind"]) or {"least": [2, 2]})["least"][1]))      # sticks beside sticks
        groups = [[item(e) for e in band if rank(e) == r] for r in range(4)]
        for lines in (rows(g, width) for g in groups if g):
            high = [_high(row) for row in lines]
            out.update(_put(lines, high, 0, y, width))
            y += sum(high)
    return out
