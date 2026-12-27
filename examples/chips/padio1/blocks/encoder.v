// A rotary encoder: its position, one up or down for each edge of A or B, and a click for every CLICK steps one way.
// A level counts once it has held for HOLD + 1 clocks. Where the encoder rests at power-up is where it starts, whatever its lines are.
`default_nettype none
module encoder #(
    parameter HOLD = 3,
    parameter CLICK = 4             // steps from one resting place of the knob to the next: 4, 2 or 1
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        a,           // A leads B: up
    input  wire        b,
    output reg  [15:0] position,
    output reg         up,          // for one clock, at a click
    output reg         down,
    output reg         missed,      // both lines changed at once, so steps were too fast to see: stays until clear
    input  wire        clear
);
    localparam integer W = $clog2(HOLD + 2);
    reg [1:0] a_s, b_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin a_s <= 2'b00; b_s <= 2'b00; end
        else begin a_s <= {a_s[0], a}; b_s <= {b_s[0], b}; end

    // ---- the filter. Until started, the lines are only followed
    reg [W-1:0] a_held, b_held;
    reg a_f, b_f, a_was, b_was, started;
    reg [W:0] wait_;
    wire a_new = a_s[1] != a_f && a_held == W'(HOLD), b_new = b_s[1] != b_f && b_held == W'(HOLD);
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            a_f <= 1'b0; b_f <= 1'b0; a_held <= 0; b_held <= 0; a_was <= 1'b0; b_was <= 1'b0; wait_ <= 0; started <= 1'b0;
        end else begin
            a_was <= a_f; b_was <= b_f;
            a_held <= a_s[1] == a_f || a_new ? 0 : a_held + 1'b1;
            b_held <= b_s[1] == b_f || b_new ? 0 : b_held + 1'b1;
            if (a_new) a_f <= a_s[1];
            if (b_new) b_f <= b_s[1];
            if (wait_ == (W+1)'(HOLD + 5)) started <= 1'b1;
            else wait_ <= wait_ + 1'b1;
        end

    // ---- one line changing is a step, and which way follows from the other
    wire step = started && ((a_f ^ a_was) ^ (b_f ^ b_was));
    wire both = started && (a_f ^ a_was) && (b_f ^ b_was);
    wire way = a_f ^ b_was;         // 1: up
    reg signed [3:0] part;          // of a click, since the last one
    wire signed [3:0] next = way ? part + 4'sd1 : part - 4'sd1;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin position <= 16'd0; part <= 4'sd0; up <= 1'b0; down <= 1'b0; missed <= 1'b0; end
        else begin
            up <= 1'b0; down <= 1'b0;
            missed <= both || (missed && !clear);
            if (step) begin
                position <= way ? position + 16'd1 : position - 16'd1;
                part <= next;
                if (next == CLICK) begin up <= 1'b1; part <= 4'sd0; end
                if (next == -CLICK) begin down <= 1'b1; part <= 4'sd0; end
            end
        end
endmodule
`default_nettype wire
