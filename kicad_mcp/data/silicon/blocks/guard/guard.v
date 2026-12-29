// Notices that the microcontroller has gone silent: nothing came from it for MS milliseconds. It also counts as silent until its first word.
`default_nettype none
module guard #(
    parameter HZ = 5000,
    parameter MS = 7
) (
    input  wire clk,
    input  wire rst_n,
    input  wire alive,              // for one clock, whenever something came
    output reg  silent,
    output reg  was_silent,         // since clear, or since power-up
    input  wire clear
);
    localparam integer KHZ = HZ / 1000;
    localparam integer W = $clog2(KHZ), M = $clog2(MS + 1);
    reg [W-1:0] part;
    reg [M-1:0] left;               // milliseconds
    wire tick = part == W'(KHZ - 1);
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin part <= 0; left <= 0; silent <= 1'b1; end
        else if (alive) begin part <= 0; left <= M'(MS); silent <= 1'b0; end
        else begin
            part <= tick ? 0 : part + 1'b1;
            if (tick && left != 0) left <= left - 1'b1;
            silent <= left == 0;
        end
    always @(posedge clk or negedge rst_n)
        if (!rst_n) was_silent <= 1'b1;
        else was_silent <= silent || (was_silent && !clear);
endmodule
`default_nettype wire
