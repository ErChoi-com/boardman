// Writes a pattern to the SDRAM and reads it back: the first WORDS words, then the words at each higher power of two, so that every address
// line has been both 0 and 1 with all others the same. bad has a 1 for each data line that was ever wrong.
`default_nettype none

module memtest #(parameter WORDS = 1024) (       // a power of 2
    input  wire        clk,
    output wire        want,
    output reg         write,
    output reg  [23:0] address,
    output wire [15:0] data,
    input  wire [15:0] got,
    input  wire        done,
    output reg         finished,
    output reg  [15:0] bad
);
    assign want = !finished;
    assign data = address[15:0] ^ {address[23:16], address[23:16]} ^ 16'h5AA5;
    always @(posedge clk)
        if (done) begin
            address <= address[23] ? 24'd0 : address < WORDS ? address + 24'd1 : address << 1;
            if (address[23]) begin write <= 1'b0; finished <= !write; end
            if (!write) bad <= bad | (got ^ data);
        end
    initial begin write = 1'b1; address = 24'd0; finished = 1'b0; bad = 16'd0; end
endmodule
`default_nettype wire
