// The C interface of a chip of the user's own, around the class Verilator made of its Verilog. Written by
// kicad_mcp/silicon/build.py, which puts the list of pins in; loaded by its sim.py and, in Renode, by model.cs.
//
// A pin is a number: its place in PINS. A call that fails gives -1 from then on, and chip_error says why.
#include "Vchip.h"
#include "verilated.h"
#if VM_TRACE
#include "verilated_vcd_c.h"
#endif
#include <cstdint>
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

namespace {
struct Chip {
    VerilatedContext ctx;
    std::unique_ptr<Vchip> top;
    std::string error;
#if VM_TRACE
    std::unique_ptr<VerilatedVcdC> vcd;
#endif
    // Registers start at random values, the same in each run, so that one without a reset doesn't look right by luck. Inputs start at 0
    Chip() {
        ctx.randReset(2); ctx.randSeed(1); ctx.traceEverOn(VM_TRACE);
        top.reset(new Vchip{&ctx, "chip"});
        for (int i = 0; i < @PINS@; i++) put(i, 0);
        top->eval();            // Verilator sees no edge in its first eval, and a reset not in step with the clock is an edge to it
    }

    int get(int pin) const {
        switch (pin) {
@GET@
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
        ctx.timeInc(@HALF_PS@);
    }
    void cycle() { put(@CLOCK@, 1); eval(); put(@CLOCK@, 0); eval(); }
    uint64_t outputs() const { uint64_t v = 0; @OUTPUTS@ return v; }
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

API void* chip_new() { try { return new Chip; } catch (...) { return nullptr; } }
API void chip_free(void* h) { delete static_cast<Chip*>(h); }
API const char* chip_error(void* h) { return static_cast<Chip*>(h)->error.c_str(); }
API int chip_get(void* h, int pin) { return static_cast<Chip*>(h)->get(pin); }
API int chip_set(void* h, int pin, int v) {
    return (int)guarded(h, [&](Chip& c) { c.put(pin, v != 0); c.eval(); return 0; });
}
// Runs n clocks, or fewer: it stops at the clock that changes an output. Returns how many are left.
API long long chip_run(void* h, long long n) {
    return guarded(h, [&](Chip& c) {
        for (const uint64_t was = c.outputs(); n > 0;) { c.cycle(); n--; if (c.outputs() != was) break; }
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
