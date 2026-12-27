// QDEC16: counts a rotary encoder, so that the microcontroller doesn't have to catch every edge.
//
// Inputs A and B of a quadrature encoder, a glitch filter, a 16-bit position that moves on every edge (four for each cycle
// of the encoder), an interrupt, and SPI to read it. Registers and timing are in README.md beside this file.
`default_nettype none

module qdec16 (
    input  wire clk,
    input  wire rst_n,
    input  wire sck,        // SPI mode 0; SCK high and low for 4 clocks of clk or more
    input  wire mosi,
    output wire miso,
    input  wire cs_n,
    input  wire a,
    input  wire b,
    output wire irq_n
);
    localparam [7:0] ID = 8'h51;
    localparam [6:0] REG_ID = 7'd0, REG_CTRL = 7'd1, REG_FILTER = 7'd2, REG_STATUS = 7'd3, REG_COUNT_L = 7'd4, REG_COUNT_H = 7'd5;

    // ---- the inputs, none of them in step with clk: two flip-flops each, and a third on SCK to see its edges
    reg [2:0] sck_s;
    reg [1:0] mosi_s, cs_s, a_s, b_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            sck_s <= 3'b000; mosi_s <= 2'b00; cs_s <= 2'b11; a_s <= 2'b00; b_s <= 2'b00;
        end else begin
            sck_s <= {sck_s[1:0], sck}; mosi_s <= {mosi_s[0], mosi}; cs_s <= {cs_s[0], cs_n};
            a_s <= {a_s[0], a}; b_s <= {b_s[0], b};
        end
    wire selected = !cs_s[1];
    wire sck_rise = selected && sck_s[2:1] == 2'b01;
    wire sck_fall = selected && sck_s[2:1] == 2'b10;

    // ---- the filter: a level counts once it has held for FILTER + 1 clocks
    reg [7:0] filter;
    wire a_f, b_f;
    qdec16_filter filter_a (.clk(clk), .rst_n(rst_n), .hold(filter), .in(a_s[1]), .out(a_f));
    qdec16_filter filter_b (.clk(clk), .rst_n(rst_n), .hold(filter), .in(b_s[1]), .out(b_f));

    // ---- the decoder: one line changing is a step, and which way follows from the other; both at once is an error
    reg a_was, b_was;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin a_was <= 1'b0; b_was <= 1'b0; end
        else begin a_was <= a_f; b_was <= b_f; end
    reg [1:0] ctrl;                         // {REVERSE, ENABLE}
    reg [2:0] irq_on;                       // for {WRAP, ERROR, MOVED}, as status
    wire moved = ctrl[0] && ((a_f ^ a_was) ^ (b_f ^ b_was));
    wire skipped = ctrl[0] && (a_f ^ a_was) && (b_f ^ b_was);
    wire up = (a_f ^ b_was) ^ ctrl[1];      // A leads B: up

    // ---- SPI: the address byte {read, address}, then data; the address goes up by one with each byte
    reg [2:0] bits;
    reg [6:0] in;                               // the bits before the one on MOSI
    reg [7:0] out;
    reg [6:0] address;
    reg       reading, addressed;
    wire [7:0] byte_in = {in, mosi_s[1]};
    wire       byte_done = sck_rise && bits == 3'd7;
    wire       write = byte_done && addressed && !reading;
    wire       load = sck_fall && bits == 3'd0 && addressed && reading;   // the next byte out, before its first bit's edge
    assign miso = out[7];

    reg [15:0] count;
    reg [7:0]  count_h_read, count_l_write;     // so that both halves are of one moment
    reg [7:0]  count_h_next;                    // a byte is taken when the one before it ends, and may never be sent
    reg        low_next;
    reg [2:0]  status;                          // {WRAP, ERROR, MOVED}
    assign irq_n = !(|(status & irq_on));

    reg [7:0] value;
    always @(*)
        case (address)
            REG_ID:      value = ID;
            REG_CTRL:    value = {1'b0, irq_on, 2'b00, ctrl};
            REG_FILTER:  value = filter;
            REG_STATUS:  value = {5'd0, status};
            REG_COUNT_L: value = count[7:0];
            REG_COUNT_H: value = count_h_read;
            default:     value = 8'h00;
        endcase

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            bits <= 3'd0; in <= 7'd0; out <= 8'd0; address <= 7'd0; reading <= 1'b0; addressed <= 1'b0;
        end else if (!selected) begin
            bits <= 3'd0; out <= 8'd0; reading <= 1'b0; addressed <= 1'b0;
        end else begin
            if (sck_rise) begin in <= byte_in[6:0]; bits <= bits + 3'd1; end
            if (byte_done && !addressed) begin addressed <= 1'b1; reading <= byte_in[7]; address <= byte_in[6:0]; end
            if (load) out <= value;
            else if (sck_fall) out <= {out[6:0], 1'b0};
            if (load || write) address <= address + 7'd1;
        end

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            ctrl <= 2'b00; irq_on <= 3'b000; filter <= 8'd0; status <= 3'b000; count <= 16'd0;
            count_h_read <= 8'd0; count_l_write <= 8'd0; count_h_next <= 8'd0; low_next <= 1'b0;
        end else begin
            if (moved) count <= up ? count + 16'd1 : count - 16'd1;
            if (!selected) low_next <= 1'b0;
            else if (load) begin low_next <= address == REG_COUNT_L; count_h_next <= count[15:8]; end
            else if (sck_rise && low_next) begin low_next <= 1'b0; count_h_read <= count_h_next; end
            // what happens in the clock that clears a flag still sets it
            status <= (status & ~(write && address == REG_STATUS ? byte_in[2:0] : 3'b000))
                      | {moved && (up ? count == 16'hFFFF : count == 16'h0000), skipped, moved};
            if (write)
                case (address)
                    REG_CTRL:    begin irq_on <= byte_in[6:4]; ctrl <= byte_in[1:0]; end
                    REG_FILTER:  filter <= byte_in;
                    REG_COUNT_L: count_l_write <= byte_in;
                    REG_COUNT_H: count <= {byte_in, count_l_write};
                    default: ;
                endcase
        end
endmodule

module qdec16_filter (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] hold,
    input  wire       in,
    output reg        out
);
    reg [7:0] held;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin out <= 1'b0; held <= 8'd0; end
        else if (in == out) held <= 8'd0;
        else if (held >= hold) begin out <= in; held <= 8'd0; end
        else held <= held + 8'd1;
endmodule
`default_nettype wire
