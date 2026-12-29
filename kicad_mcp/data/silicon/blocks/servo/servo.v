// Pulses for hobby servos: every 20 ms one of 0.5 ms + 8 us for each step of width. A servo gets none until it is switched on, and a pulse
// that has begun is always finished: width, on and safe count from the next frame.
`default_nettype none
module servo #(
    parameter HZ = 1000000,
    parameter N = 4
) (
    input  wire           clk,
    input  wire           rst_n,
    input  wire [8*N-1:0] width,
    input  wire [N-1:0]   on,
    input  wire           safe,     // 1: no pulses, which most servos take as "let go"
    output reg  [N-1:0]   pulse
);
    localparam integer US = HZ / 1000000;           // clocks in a microsecond
    localparam integer W = US > 1 ? $clog2(US) : 1;
    localparam [14:0] FRAME = 15'd19999, SHORTEST = 15'd500;
    reg [W-1:0] part;
    reg [14:0]  t;
    wire tick = part == W'(US - 1);
    wire begins = tick && t == FRAME;
    reg [8*N-1:0] now;
    integer i;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin part <= 0; t <= 15'd0; pulse <= 0; now <= 0; end
        else begin
            part <= tick ? 0 : part + 1'b1;
            if (tick) t <= begins ? 15'd0 : t + 15'd1;
            if (begins) begin now <= width; pulse <= safe ? 0 : on; end
            else if (tick)
                for (i = 0; i < N; i = i + 1)
                    if (t == SHORTEST - 15'd1 + {4'd0, now[8*i +: 8], 3'd0}) pulse[i] <= 1'b0;
        end
endmodule
`default_nettype wire
