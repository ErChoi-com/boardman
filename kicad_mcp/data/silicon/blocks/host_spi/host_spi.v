// The chip's registers, read and written over SPI mode 0. The first byte is {read, address}, then come the data; the address goes up by
// one with each byte. SCK stays high and low for 4 clocks of clk or more.
`default_nettype none
module host_spi (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sck,
    input  wire       mosi,
    output wire       miso,
    input  wire       cs_n,
    output reg  [6:0] address,      // of the byte that load, write or value is about
    output wire       load,         // value is taken now, to go out next. It may never be sent: nothing may change by this
    input  wire [7:0] value,
    output wire       taken,        // the byte loaded from taken_address is being sent now: what reading it changes, changes now
    output reg  [6:0] taken_address,
    output wire [7:0] sent,         // what was loaded: only what the reader sees may be cleared by the reading
    output wire       write,        // data goes to address
    output wire [7:0] data,
    output wire       active        // a byte has come
);
    // none of these is in step with clk: two flip-flops each, and a third on SCK to see its edges
    reg [2:0] sck_s;
    reg [1:0] mosi_s, cs_s;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin sck_s <= 3'b000; mosi_s <= 2'b00; cs_s <= 2'b11; end
        else begin sck_s <= {sck_s[1:0], sck}; mosi_s <= {mosi_s[0], mosi}; cs_s <= {cs_s[0], cs_n}; end
    wire selected = !cs_s[1];
    wire sck_rise = selected && sck_s[2:1] == 2'b01;
    wire sck_fall = selected && sck_s[2:1] == 2'b10;

    reg [2:0] bits;
    reg [6:0] in;                   // the bits before the one on MOSI
    reg [7:0] out;
    reg       reading, addressed, loaded;
    assign data = {in, mosi_s[1]};
    assign active = sck_rise && bits == 3'd7;
    assign write = active && addressed && !reading;
    assign load = sck_fall && bits == 3'd0 && addressed && reading;
    assign taken = sck_rise && loaded;
    assign miso = out[7];
    assign sent = out;              // whole while taken is 1: its first bit is still on the way
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            bits <= 3'd0; in <= 7'd0; out <= 8'd0; address <= 7'd0; reading <= 1'b0; addressed <= 1'b0;
            loaded <= 1'b0; taken_address <= 7'd0;
        end else if (!selected) begin
            bits <= 3'd0; out <= 8'd0; reading <= 1'b0; addressed <= 1'b0; loaded <= 1'b0;
        end else begin
            if (sck_rise) begin in <= data[6:0]; bits <= bits + 3'd1; loaded <= 1'b0; end
            if (active && !addressed) begin addressed <= 1'b1; reading <= data[7]; address <= data[6:0]; end
            if (load) begin out <= value; loaded <= 1'b1; taken_address <= address; end
            else if (sck_fall) out <= {out[6:0], 1'b0};
            if (load || write) address <= address + 7'd1;
        end
endmodule
`default_nettype wire
