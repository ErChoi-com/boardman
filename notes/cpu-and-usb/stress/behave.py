import sys; sys.path.insert(0,"/tmp/claude-0/s/593797101788/scratchpad/stress")
import files as X
T=X.T
src=T.SOURCE.read_text()
X.O.joinpath("fwsrc").mkdir(exist_ok=True)
new=src.replace("        else if (c == 'x') crash();","""        else if (c == 'x') crash();
        else if (c == 'H') { IRQOFF; for (;;) { } }
        else if (c == 'O') number(deep(1));
        else if (c == 'F') { UNDEF; }
        else if (c == 'N') { *(volatile uint32_t *)0x00000001 = 5; put('N'); put('\\n'); }
        else if (c == 'W') { put('W'); for (;;) { __asm__ volatile("wfi_or_sleep"); } }""").replace("int main(void) {","""#if defined(__AVR__)
#define IRQOFF cli()
#define UNDEF __asm__ volatile(".word 0xffff")
#else
#define IRQOFF __asm__ volatile("cpsid i")
#define UNDEF __asm__ volatile(".short 0xde00")
#endif
static uint32_t __attribute__((noinline)) deep(uint32_t n) { volatile uint32_t a[16]; a[n & 15] = n; if (n == 0xFFFFFFFFu) return 0; return deep(n + 1) + a[n & 15]; }
int main(void) {""").replace("        else if (c == 'W') { put('W'); for (;;) { __asm__ volatile(\"wfi_or_sleep\"); } }","        else if (c == 'Z') { }")
p=X.O/"fwsrc"/"contract.c"; p.write_text(new); T.SOURCE=p; T._MADE.clear()
loop=new.replace("    init();\n    for (const char *s","    init();\n    reset();\n    for (const char *s") if False else new.replace("    for (const char *s = \"boot\\n\"; *s;) put(*s++);","    for (const char *s = \"boot\\n\"; *s;) put(*s++);\n#ifdef LOOP\n    reset();\n#endif")
for chip in sys.argv[1:] or T.CHIPS:
    elf=T._build(chip); u=T.CHIPS[chip][3]
    for c,n in (("H","hangs, interrupts off"),("O","stack overflow"),("F","undefined instruction"),("N","write to address 1"),("x","jump into nothing"),("r","reset once")):
        r=X.run(chip,elf,seconds=0.4,inputs=[{"at":0.05,"uart":u,"text":c},{"at":0.3,"uart":u,"text":"n"}])
        d=r[1]; print(f"{chip:10} | {n:24} | {r[0][:420]}"+(f" | after: {d['inputs'][-1]['uart']} notes={[x[:200] for x in d['not_modelled'] if 'firmware' in x.lower() and 'pin file' not in x or 'reset the' in x]} lastled={d['leds'][-1:]}" if d else ""),flush=True)
