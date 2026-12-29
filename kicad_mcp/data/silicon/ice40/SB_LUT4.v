// A table of four inputs of an iCE40, for a design that names one so that Yosys leaves it as it is. See SB_IO.v.
module SB_LUT4 #(parameter [15:0] LUT_INIT = 16'd0) (output wire O, input wire I0, input wire I1, input wire I2, input wire I3);
    assign O = LUT_INIT[{I3, I2, I1, I0}];
endmodule
