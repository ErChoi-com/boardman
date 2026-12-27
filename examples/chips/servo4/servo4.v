// Four servo pulses, 0.5 to 2.5 ms long every 20 ms, set over eight plain wires. The reset is active high.
module servo4 (
    input  wire       clock,        // 1 MHz
    input  wire       reset,
    input  wire       load,         // on its rising edge, the servo chosen by channel gets width
    input  wire [1:0] channel,
    input  wire [7:0] width,        // the pulse is 500 us + 8 us for each
    output reg  [3:0] pulse,
    output wire       frame         // high in the first microsecond of each 20 ms
);
    reg [14:0] t;
    reg [2:0]  l;
    reg [7:0]  w0, w1, w2, w3;
    assign frame = t == 0;
    always @(posedge clock or posedge reset)
        if (reset) begin
            t <= 0; l <= 0; pulse <= 0;
            w0 <= 8'd125; w1 <= 8'd125; w2 <= 8'd125; w3 <= 8'd125;     // the middle: 1.5 ms
        end else begin
            t <= t == 15'd19999 ? 15'd0 : t + 15'd1;
            l <= {l[1:0], load};
            if (l[1] && !l[2]) case (channel)
                2'd0: w0 <= width;
                2'd1: w1 <= width;
                2'd2: w2 <= width;
                2'd3: w3 <= width;
            endcase
            pulse <= {t < 15'd500 + {4'd0, w3, 3'd0}, t < 15'd500 + {4'd0, w2, 3'd0},
                      t < 15'd500 + {4'd0, w1, 3'd0}, t < 15'd500 + {4'd0, w0, 3'd0}};
        end
endmodule
