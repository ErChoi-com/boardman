// The cell of a pin of an iCE40, for the simulation of a design that names it. After Lattice's technology library; Yosys and nextpnr have
// their own. kicad_mcp/silicon/build.py gives Verilator this folder for modules it finds nowhere else.
module SB_IO #(
    parameter [5:0] PIN_TYPE = 6'b000000,       // [5:4] 00 no output, 01 always on, 10 OUTPUT_ENABLE, 11 its register; [3:0] below
    parameter [0:0] PULLUP = 1'b0, NEG_TRIGGER = 1'b0,
    parameter IO_STANDARD = "SB_LVCMOS"
) (
    inout wire PACKAGE_PIN, input wire LATCH_INPUT_VALUE, input wire CLOCK_ENABLE, input wire INPUT_CLK, input wire OUTPUT_CLK,
    input wire OUTPUT_ENABLE, input wire D_OUT_0, input wire D_OUT_1, output wire D_IN_0, output wire D_IN_1
);
    /* verilator lint_off LATCH */
    /* verilator lint_off MULTIDRIVEN */
    wire in_clk = INPUT_CLK ^ NEG_TRIGGER, out_clk = OUTPUT_CLK ^ NEG_TRIGGER;
    reg in_0, in_1, out_0, out_1, on, held;
    always @(posedge in_clk)  if (CLOCK_ENABLE) in_0 <= PACKAGE_PIN;
    always @(negedge in_clk)  if (CLOCK_ENABLE) in_1 <= PACKAGE_PIN;
    always @(posedge out_clk) if (CLOCK_ENABLE) begin out_0 <= D_OUT_0; on <= OUTPUT_ENABLE; end
    always @(negedge out_clk) if (CLOCK_ENABLE) out_1 <= D_OUT_1;
    always @(*) if (!PIN_TYPE[1] || !LATCH_INPUT_VALUE) held = PIN_TYPE[0] ? PACKAGE_PIN : in_0;
    assign D_IN_0 = held;
    assign D_IN_1 = in_1;
    wire out = PIN_TYPE[3] ? (PIN_TYPE[2] ? !out_0 : D_OUT_0) : PIN_TYPE[2] || out_clk ? out_0 : out_1;
    generate
        if (PIN_TYPE[5:4] == 2'b01)      assign PACKAGE_PIN = out;
        else if (PIN_TYPE[5:4] == 2'b10) assign PACKAGE_PIN = OUTPUT_ENABLE ? out : 1'bz;
        else if (PIN_TYPE[5:4] == 2'b11) assign PACKAGE_PIN = on ? out : 1'bz;
    endgenerate
endmodule
