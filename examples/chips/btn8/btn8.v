// BTN8: eight buttons on three wires, without bounce.
//
// Each button joins its pin to ground (a pull-up resistor on the board holds it high). A press or a release counts once the
// pin has been still for HOLD clocks. SPI gives the buttons in one byte, 1 for pressed, button 7 first; IRQ_N is low from a
// change until that byte has been read. Timing and use are in README.md beside this file.
`default_nettype none

module btn8 #(
    parameter [15:0] HOLD = 16'd5000        // clocks: 5 ms at 1 MHz
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] btn_n,
    input  wire       sck,                  // SPI mode 3; SCK high and low for 4 clocks of clk or more
    input  wire       mosi,                 // not used: there is nothing to write
    output wire       miso,
    input  wire       cs_n,
    output reg        irq_n
);
    // ---- the inputs, none of them in step with clk: two flip-flops each, and a third where an edge matters
    reg [7:0] btn_s0, btn_s1;
    reg [2:0] sck_s, cs_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            btn_s0 <= 8'hFF; btn_s1 <= 8'hFF; sck_s <= 3'b111; cs_s <= 3'b111;
        end else begin
            btn_s0 <= btn_n; btn_s1 <= btn_s0; sck_s <= {sck_s[1:0], sck}; cs_s <= {cs_s[1:0], cs_n};
        end

    // ---- one timer for all eight: it starts again whenever any pin differs from the clock before
    reg [7:0]  btn_was, pressed;
    reg [15:0] still;
    wire       settled = still == HOLD;
    wire       change = settled && pressed != ~btn_was;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            btn_was <= 8'hFF; pressed <= 8'h00; still <= 16'd0;
        end else begin
            btn_was <= btn_s1;
            if (btn_s1 != btn_was) still <= 16'd0;
            else if (!settled) still <= still + 16'd1;
            if (change) pressed <= ~btn_was;
        end

    // ---- SPI: the byte is taken when CS falls and moves on each falling edge of SCK but the first
    reg [7:0] out;
    reg       first;                        // no falling edge of SCK yet
    wire start = cs_s[2:1] == 2'b10;
    wire sck_fall = !cs_s[1] && sck_s[2:1] == 2'b10;
    assign miso = out[7];
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            out <= 8'h00; first <= 1'b1; irq_n <= 1'b1;
        end else begin
            if (start) begin out <= pressed; first <= !sck_fall; end     // both edges can come in one clock
            else if (sck_fall) begin first <= 1'b0; if (!first) out <= {out[6:0], 1'b0}; end
            // a change that comes while the byte goes out is not in it, and keeps the interrupt on
            if (change) irq_n <= 1'b0;
            else if (start) irq_n <= 1'b1;
        end

    wire unused = &{1'b0, mosi};
endmodule
`default_nettype wire
