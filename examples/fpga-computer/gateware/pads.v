// Pins whose last register is in the pin's own cell (Lattice's SB_IO), so that they all change together. Two neighbouring
// cells share their clocks, so every one gets both, whether it uses them or not: then any pin can be beside any other.
`default_nettype none

// DDR: high is on the pin while clk is high and low while it is low, both taken at one rising edge. Otherwise high alone, for the whole clock.
module out_pad #(parameter DDR = 0) (input wire clk, input wire high, input wire low, output wire pad);
    reg low_later = 1'b0;                   // the cell takes the second half at the falling edge, when `low` has already changed
    always @(posedge clk) low_later <= low;
    SB_IO #(.PIN_TYPE(DDR ? 6'b010000 : 6'b010100)) cell_ (.PACKAGE_PIN(pad), .OUTPUT_CLK(clk), .D_OUT_0(high), .D_OUT_1(low_later),
        .CLOCK_ENABLE(1'b1), .OUTPUT_ENABLE(1'b1), .INPUT_CLK(clk), .LATCH_INPUT_VALUE(1'b0), .D_IN_0(), .D_IN_1());
endmodule

// A pin that works both ways: out while on is 1, and in is what was on the pin at the last rising edge.
module both_pad (input wire clk, input wire on, input wire out, output wire in, inout wire pad);
    SB_IO #(.PIN_TYPE(6'b101000)) cell_ (.PACKAGE_PIN(pad), .INPUT_CLK(clk), .D_IN_0(in), .D_OUT_0(out), .OUTPUT_ENABLE(on),
        .CLOCK_ENABLE(1'b1), .OUTPUT_CLK(clk), .D_OUT_1(1'b0), .LATCH_INPUT_VALUE(1'b0), .D_IN_1());
endmodule

// A signal later by STEPS logic cells, which do nothing else. Only as long as the FPGA makes them: README.md has the figures.
module delay #(parameter STEPS = 1) (input wire in, output wire out);
    wire [STEPS:0] at;
    assign at[0] = in;
    assign out = at[STEPS];
    genvar i;
    generate for (i = 0; i < STEPS; i = i + 1) begin : step
        (* keep *) SB_LUT4 #(.LUT_INIT(16'hFF00)) same (.O(at[i + 1]), .I0(1'b0), .I1(1'b0), .I2(1'b0), .I3(at[i]));
    end endgenerate
endmodule
`default_nettype wire
