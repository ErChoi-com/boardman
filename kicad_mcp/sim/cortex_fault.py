"""What a Cortex-M's fault registers say (ARMv7-M B3.2.15..18), for a run that ended in one."""
FAULT_REGISTERS = (0xE000ED28, 0xE000ED2C, 0xE000ED34, 0xE000ED38)       # CFSR, HFSR, MMFAR, BFAR
NO_FAULT_REGISTERS = ("stm32f0", "stm32l0")                             # Cortex-M0 and M0+ have none: that they stopped in a fault is all they tell
FAULTS = {0: "instruction fetched from a forbidden address", 1: "data access to a forbidden address", 3: "memory fault on leaving an exception",
          4: "memory fault on entering an exception (stack overflow?)", 8: "bus error on an instruction fetch", 9: "bus error on a data access",
          10: "bus error on a write, reported late", 11: "bus error on leaving an exception", 12: "bus error on entering an exception (stack overflow?)",
          16: "undefined instruction", 17: "a jump to an address without the Thumb bit", 18: "a bad return from an exception",
          19: "a coprocessor or FPU instruction while it is off", 24: "an access that is not aligned", 25: "a division by zero"}


def fault(cfsr: int, hfsr: int, mmfar: int, bfar: int) -> dict | None:
    """{why: [text], CFSR, HFSR, address?} when the registers hold a fault, else None."""
    if not cfsr and not hfsr & (1 << 30 | 1 << 1):
        return None
    out = {"why": [t for bit, t in FAULTS.items() if cfsr >> bit & 1] or ["see HFSR"], "CFSR": f"{cfsr:#010x}", "HFSR": f"{hfsr:#010x}"}
    if cfsr >> 7 & 1:
        out["address"] = f"{mmfar:#010x}"
    elif cfsr >> 15 & 1:
        out["address"] = f"{bfar:#010x}"
    return out
