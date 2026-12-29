// Outputs that are on for part of the time, for LEDs and small motors: level 0 is always off, 255 always on.
`default_nettype none
module pwm #(
    parameter HZ = 1000000,
    parameter N = 4,
    parameter RATE = 1000           // times a second, about: HZ / 255 / RATE in whole clocks
) (
    input  wire           clk,
    input  wire           rst_n,
    input  wire [8*N-1:0] level,
    input  wire           safe,     // 1: all off, at once
    output reg  [N-1:0]   out
);
    localparam integer STEP = HZ / 255 / RATE > 0 ? HZ / 255 / RATE : 1;
    localparam integer W = STEP > 1 ? $clog2(STEP) : 1;
    reg [W-1:0] part;
    reg [7:0]   t;                  // 0 to 254
    wire tick = part == W'(STEP - 1);
    integer i;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin part <= 0; t <= 8'd0; out <= 0; end
        else begin
            part <= tick ? 0 : part + 1'b1;
            if (tick) t <= t == 8'd254 ? 8'd0 : t + 8'd1;
            for (i = 0; i < N; i = i + 1) out[i] <= !safe && t < level[8*i +: 8];
        end
endmodule
`default_nettype wire
