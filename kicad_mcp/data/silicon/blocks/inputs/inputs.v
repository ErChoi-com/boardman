// Buttons and switches without bounce. Each pin is looked at four times in MS milliseconds, and a new level counts when four looks
// in a row have it, so what is shorter never counts.
`default_nettype none
module inputs #(
    parameter HZ = 44000,
    parameter N = 8,
    parameter MS = 3,
    parameter LOW = 1               // 1: a pin at 0 is on, as with a button to ground
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [N-1:0] in,
    output reg  [N-1:0] state,      // 1: on
    output reg  [N-1:0] on,         // for one clock, when it goes on
    output reg  [N-1:0] off
);
    localparam integer LOOK = HZ / 4000 * MS;       // clocks from one look to the next
    localparam integer W = $clog2(LOOK);
    localparam [W-1:0] LAST = W'(LOOK - 1);
    reg [W-1:0] time_;
    wire look = time_ == LAST;
    reg [N-1:0] s0, s1, was1, was2, was3;
    wire [N-1:0] all_on = s1 & was1 & was2 & was3, all_off = ~(s1 | was1 | was2 | was3);
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            time_ <= 0; s0 <= 0; s1 <= 0; was1 <= 0; was2 <= 0; was3 <= 0; state <= 0; on <= 0; off <= 0;
        end else begin
            time_ <= look ? 0 : time_ + 1'b1;
            s0 <= LOW != 0 ? ~in : in; s1 <= s0;
            on <= 0; off <= 0;
            if (look) begin
                was1 <= s1; was2 <= was1; was3 <= was2;
                state <= (state | all_on) & ~all_off;
                on <= all_on & ~state; off <= all_off & state;
            end
        end
endmodule
`default_nettype wire
