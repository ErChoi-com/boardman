"""<ONE SENTENCE: the rule this file holds for every input, e.g. "Moving a schematic symbol and
moving it back leaves the netlist exactly as it was.">

<Why the rule matters, and which bug (if any) made it worth stating.>

HOW TO USE: copy to tests/test_<feature>.py, pick the template(s) from kicad_mcp/generated_tests/properties.py
(DiscordBot's property templates, plus catches) that state your rule, fill in every <...>,
delete the rest. Run:  .venv/Scripts/python.exe tests/run_tests.py <feature>

    idempotent(f, gen)                f(f(x)) == f(x)           annotate twice = annotate once
    idempotent_in_place(act, gen)     acting again changes      sync, fill_zones, tidy_silkscreen
                                      nothing
    round_trip(enc, dec, gen)         dec(enc(x)) == x          sexpr parse/format, export/import
    undoes(do, undo, gen)             do then undo restores     move there and back, add then delete
    postcondition(f, gen, holds)      every answer passes a     generated footprint: courtyard holds
                                      cheap check               every pad, pads don't overlap
    bounded(f, gen, lo=, hi=)         stays in limits           CPL rotation in [0, 360)
    deterministic(f, gen)             same in, same out         placer, router with a fixed seed
    order_independent(f, gen)         input order irrelevant    BOM grouping
    matches_reference(f, ref, gen)    agrees with the obvious   pin positions vs kicad-cli netlist
                                      (slow) version
    never_crashes(f, gen, allowed=)   only allowed errors       hostile tool arguments
    equivalence_relation(same, gen)   "the same as" works both  two names of one net
                                      ways and in chains
    stateful(real, model, steps)      random op sequences agree sch_apply ops vs a simple model
                                      with a simple model
    catches(check, gen, break_it=)    passes as made, fails     check_board fails when R2 is edited,
                                      once a mistake is put in  naming R2's net
    for_all(gen, check)               anything else

State that is a plain set, map, queue or counter under another name has its rules written already
(quality/structures.py: `from quality import structures as ST`); reopen= adds a save-and-load step:

    ST.behaves_like(make, ST.a_map(keys, values, put=, get=, delete=, items=), reopen=)    fields, tables
    ST.behaves_like(make, ST.a_set(items, add=, remove=, contains=, members=), reopen=)    an index
    ST.behaves_like(make, ST.a_queue(items, push=, pop=, order="fifo"|"lifo"|"priority"))  work waiting
    ST.behaves_like(make, ST.a_counter(keys, add=, get=, reset=))                          totals

What must hold when something goes wrong or goes on for long (`from quality import failures as F`)
and with several threads (`from quality import threads as T`); each file starts with its guide:

    F.survives_faults(save, load, gen)      killed, disk full, file busy: the old file or the new
    F.spares_the_rest(run, gen)             one bad item costs only itself
    F.resources_returned(use, held, gen)    what is taken is given back, also after an error
    F.no_leak(use, gen)                     memory does not grow with each use
    F.calls_at_most(use, gen, times=)       an expensive call is not repeated
    T.safe_under_threads(make, act, gen, holds=)  nothing lost, no deadlock
    T.linearizable(make, model, steps)      calls at once answer as some order one by one would
    T.no_starvation(make, wait=, rival=, patience=)  whoever waits gets a turn
    T.finishes_within(f, gen, seconds=)     it ends in time

Choose what to test from what could go wrong, not from this list. Every test must be able to
fail for a real mistake: name that mistake in its docstring. If you can't name one, don't write
the test (a law that holds by construction, like KVL in a SPICE solution, checks nothing).

A generator is gen(rng) -> case, rng a seeded random.Random; return P.SKIP for a case the rule
does not cover. Generate the hard cases (empty, duplicates, rotations, bottom side, sheet reuse),
not only typical ones. A failure names the template, seed and case; replay with seeds=[seed].
KiCad calls are slow: pass seeds=range(N) with a small N (10-30) when each case touches files.

Fixtures (tests/conftest.py): work (scratch dir), project (empty KiCad project paths), board (a
50x40 mm outlined board). Every test runs in its own working dir and fails if it writes into
the repository; ResourceWarning is an error.
"""
from __future__ import annotations

from quality import properties as P

# from kicad_mcp import <module> as M

ALLOWED = (ValueError, KeyError, FileNotFoundError, FileExistsError, TypeError)


def _gen_<case>(rng):
    """<A plausible input, drawn from rng, leaning toward the hard cases.>"""
    return {"<arg>": rng.choice(["<a>", "<b>"])}


def test_<feature>_<rule>(project):
    def f(case):
        return None  # <M.function(project["board"], **case)>

    def holds(case, out):
        assert out is not None, "<what must be true of out>"

    P.postcondition(f, _gen_<case>, holds, seeds=range(20))
