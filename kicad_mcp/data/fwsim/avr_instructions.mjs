// avr8js's instructions with its faults put right, each found by running random programs on it and on simavr (tests/test_fwsim_avr.py) and
// settled by the AVR Instruction Set Manual (DS40002198); and an instruction found in a table of all opcodes, where avr8js asks for one kind after
// the other. It is avr8js's own file, changed as it is read: the package is pinned, and a text that isn't there is an error.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const FAULTS = [        // [what it says, what it should, how often it says it]
  [/1 & (?=\(\(|\(R \| value\))/g, '8 & ', 11],                                         // H: what bit 3 passes on, not bit 0
  ['cpu.writeData((A >> 3) + 32, R & ~mask, mask);', '$&\n        cpu.cycles++;', 1],   // CBI takes 2 cycles, as SBI
  ['128 === R', 'value === 128', 1],                                                    // NEG of -128 overflows
  ['(0xffff & R ? 2 : 0)', '(0xffff & R ? 0 : 2)', 1],                                  // FMULSU: Z is for a product of 0
  [/(SBIW, [^]*?)0xc0;([^]*?)\n *sreg \|= 8 & \(.*/, '$10xe0;$2', 1],                   // SBIW leaves H alone
];

const KIND = /^ {4}(?:else )?if \(([^]*?)\) \{\n([^]*?)^ {4}\}$/gm;

export function avrInstructions(lib) {
  let text = readFileSync(join(lib, 'dist/cjs/cpu/instruction.js'), 'utf8').replaceAll('\r', '');
  for (const [from, to, often] of FAULTS) {
    const parts = text.split(from).length - 1, found = from instanceof RegExp && !from.global ? +from.test(text) : parts;
    if (found !== often) throw new Error(`avr8js in ${lib} isn't the version boardman knows`);
    text = text.replace(from, to);
  }
  const start = text.indexOf('function avrInstruction(cpu)'), helpers = text.slice(text.indexOf('function '), start);
  const kinds = [...text.slice(start).matchAll(KIND)], rest = text.slice(start).replace(KIND, '').trim().split('\n').map(s => s.trim()).filter(Boolean);
  if (rest.join('') !== 'function avrInstruction(cpu) {const opcode = cpu.progMem[cpu.pc];cpu.pc = (cpu.pc + 1) % cpu.progMem.length;cpu.cycles++;}')
    throw new Error(`the instructions in ${lib} can't be told apart: ${rest}`);
  const [is, run] = new Function(`${helpers}
    return [[${kinds.map(k => `opcode => ${k[1]}`)}], [${kinds.map(k => `(cpu, opcode) => {${k[2]}}`)}, () => {}]];`)();
  const table = Array.from({ length: 65536 }, (_, opcode) => { const i = is.findIndex(f => f(opcode)); return run[i < 0 ? kinds.length : i]; });
  return cpu => {
    const opcode = cpu.progMem[cpu.pc];
    table[opcode](cpu, opcode);
    cpu.pc = (cpu.pc + 1) % cpu.progMem.length;
    cpu.cycles++;
  };
}
