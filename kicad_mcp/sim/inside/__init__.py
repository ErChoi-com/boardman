"""What goes on inside while the bench runs: one line of events from the outside, the circuit, the chip and the firmware.

    events.py     what an event is; nothing in it knows a simulator, a design or a chip
    source.py     Source: something that tells events. sources/ has one class for each: the hands and eyes outside, the
                  circuit, and the chip with its firmware in each simulator
    recorder.py   puts the sources' events on one line, finds what caused what, and cuts the line into stories
    pane.py       Pane: one way to look at it. panes/ has one class for each, drawn by bench_ui/panes/<name>.js
    view.py       the view of one bench: opens the sources that fit its run, and tells the page

A simulator more, or a pane more, is a class more in its folder; it is found there by itself.
"""
