// The C interface of a chip of the user's own, around the class Verilator made of its Verilog. Written by
// kicad_mcp/silicon/build.py, which puts the list of pins in; loaded by its sim.py and, in Renode, by model.cs.
//
// A pin is a number: its place in PINS. A call that fails gives -1 from then on, and chip_error says why.
#include "Vchip.h"
#include "verilated.h"
#if VM_TRACE
#include "verilated_vcd_c.h"
#endif
#include <bitset>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <memory>
#include <string>
#if defined(_WIN32)
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

// What Verilator's own versions of these do is end the process, and with it Renode
struct Stopped { std::string why; };
static std::string at(const char* file, int line) { return std::string(file) + ":" + std::to_string(line); }
void vl_finish(const char* file, int line, const char*) VL_MT_UNSAFE { throw Stopped{"$finish at " + at(file, line)}; }
void vl_stop(const char* file, int line, const char*) VL_MT_UNSAFE { throw Stopped{"$stop or a failed assertion at " + at(file, line)}; }
void vl_fatal(const char* file, int line, const char*, const char* msg) VL_MT_UNSAFE { throw Stopped{at(file, line) + ": " + msg}; }
// Memory that a file should have filled and didn't is no small matter
void vl_warn(const char* file, int line, const char*, const char* msg) VL_MT_UNSAFE {
    if (std::strstr(msg, "file not found")) throw Stopped{std::string(msg) + ": " + file + " (files are looked for from the chip's folder)"};
    std::fprintf(stderr, "%s: %s\n", at(file, line).c_str(), msg);
}

namespace {
// $readmemh and $fopen take a name from the working folder, which in Renode is Renode's own: for the chip's start it is the chip's
struct InFolder {
    std::filesystem::path before = std::filesystem::current_path();
    explicit InFolder(const char* folder) { std::filesystem::current_path(std::filesystem::u8path(folder)); }
    ~InFolder() { std::error_code ignored; std::filesystem::current_path(before, ignored); }
};

struct Chip {
    VerilatedContext ctx;
    std::unique_ptr<Vchip> top;
    std::string error;
    uint64_t moments = 0;       // of 1 ps, given to pin changes since the last half clock, so that a waveform shows them in order
#if VM_TRACE
    std::unique_ptr<VerilatedVcdC> vcd;
#endif
    // Registers start at random values, the same for the same seed, so that one without a reset doesn't look right by luck. Inputs start
    // at 0. fault: which of the faults planted in the Verilog is there (planted.py), 0 for none
    void start(int seed, int fault) {
        ctx.randReset(2); ctx.randSeed(seed); ctx.traceEverOn(VM_TRACE);
        top.reset(new Vchip{&ctx, "chip"});
        for (int i = 0; i < @PINS@; i++) put(i, 0);
        @FAULT@
        (void)fault;
        top->eval();            // Verilator sees no edge in its first eval, and a reset not in step with the clock is an edge to it
    }

    int get(int pin) const {
        switch (pin) {
@GET@
        }
        return 0;
    }
    int given(int pin) const {          // what was put on a pin, which on an inout can differ from its level
        switch (pin) {
@GIVEN@
        }
        return 0;
    }
    void put(int pin, unsigned v) {
        switch (pin) {
@SET@
        }
    }
    void eval() {
        top->eval();
#if VM_TRACE
        if (vcd) vcd->dump(ctx.time());
#endif
    }
    void change(int pin, unsigned v) {
        if (moments + 1 < @HALF_PS@) { ctx.timeInc(1); moments++; }
        put(pin, v);
        eval();
    }
    void half(unsigned level) { ctx.timeInc(@HALF_PS@ - moments); moments = 0; put(@CLOCK@, level); eval(); }
    void cycle() { half(1); half(0); }
    std::bitset<@PINS@> outputs() const { std::bitset<@PINS@> v; @OUTPUTS@ return v; }
};

template <class F> long long guarded(void* h, F f) {
    Chip* c = static_cast<Chip*>(h);
    if (!c->error.empty()) return -1;
    try { return f(*c); }
    catch (const Stopped& s) { c->error = s.why; }
    catch (const std::exception& e) { c->error = e.what(); }
    return -1;
}
}  // namespace

// folder: the chip's, in UTF-8. The chip is there even if it stopped at once: chip_error says so.
API void* chip_start(const char* folder, int seed, int fault) {
    Chip* c = new Chip;
    guarded(c, [&](Chip& chip) { InFolder there(folder); chip.start(seed, fault); return 0; });
    return c;
}
API void* chip_new(const char* folder) { return chip_start(folder, 1, 0); }
API void chip_free(void* h) { delete static_cast<Chip*>(h); }
API const char* chip_error(void* h) { return static_cast<Chip*>(h)->error.c_str(); }
API int chip_get(void* h, int pin) { return static_cast<Chip*>(h)->top ? static_cast<Chip*>(h)->get(pin) : 0; }
API int chip_given(void* h, int pin) { return static_cast<Chip*>(h)->top ? static_cast<Chip*>(h)->given(pin) : 0; }
API int chip_set(void* h, int pin, int v) {
    return (int)guarded(h, [&](Chip& c) { c.change(pin, v != 0); return 0; });
}
// 64 pins at once from the first on, a bit for each: a port has no more; and those of mask set in one moment
API unsigned long long chip_all(void* h, int first) {
    Chip* c = static_cast<Chip*>(h);
    unsigned long long v = 0;
    if (c->top) for (int i = 0; i < 64 && first + i < @PINS@; i++) v |= (unsigned long long)c->get(first + i) << i;
    return v;
}
API int chip_put(void* h, int first, unsigned long long mask, unsigned long long v) {
    return (int)guarded(h, [&](Chip& c) {
        if (c.moments + 1 < @HALF_PS@) { c.ctx.timeInc(1); c.moments++; }
        for (int i = 0; i < 64 && first + i < @PINS@; i++) if (mask >> i & 1) c.put(first + i, v >> i & 1);
        c.eval();
        return 0;
    });
}
// Runs n clocks, or fewer: it stops at the clock that changes an output. Returns how many are left.
API long long chip_run(void* h, long long n) {
    return guarded(h, [&](Chip& c) {
        for (const auto was = c.outputs(); n > 0;) { c.cycle(); n--; if (c.outputs() != was) break; }
        return n;
    });
}
API int chip_trace(void* h, const char* path) {
#if VM_TRACE
    return (int)guarded(h, [&](Chip& c) {
        if (c.vcd) c.vcd->close();
        c.vcd.reset(path ? new VerilatedVcdC : nullptr);
        if (path) { c.top->trace(c.vcd.get(), 99); c.vcd->open(path); if (!c.vcd->isOpen()) throw Stopped{std::string("can't write ") + path}; }
        return 0;
    });
#else
    return -1;
#endif
}
