// One word at a time to and from an SDRAM like the MT48LC16M16A2: 4 banks of 8192 rows of 512 words of 16 bits, CAS latency 2.
//
// want, write, address and data stay until done is 1 for a clock; got is what was read from then on. Every command gets 5 clocks, which at
// 25 MHz (200 ns) is longer than any wait the data sheet asks for but the first. The SDRAM's clock rises in the middle of ours.
`default_nettype none

module sdram #(
    parameter HZ = 25_000_000,
    parameter START_US = 200,           // from power to the first command
    parameter REFRESH_NS = 7_500        // every row of 8192 within 64 ms is one refresh each 7812 ns; this leaves room for the access before it
) (
    input  wire        clk,
    input  wire        want, write,
    input  wire [23:0] address,         // bank, row, column
    input  wire [15:0] data,
    output reg  [15:0] got,
    output reg         done,
    output reg         cke,
    output reg  [3:0]  command,         // CS, RAS, CAS, WE, all active low
    output reg  [1:0]  bank,
    output reg  [12:0] a,
    output wire        mask,
    output reg  [15:0] out,
    output reg         out_on,
    input  wire [15:0] in               // what was on the pins at the last rising edge
);
    localparam [3:0] MODE = 4'b0000, REFRESH = 4'b0001, PRECHARGE = 4'b0010, ACTIVE = 4'b0011, WRITE = 4'b0100, READ = 4'b0101, NOP = 4'b0111;
    localparam [12:0] ALL_BANKS = 13'h0400, CLOSE_AFTER = 13'h0400;     // A10
    localparam [12:0] SETTINGS = 13'h0020;                              // one word, CAS latency 2
    localparam integer START = HZ / 1_000_000 * START_US, REFRESH_EACH = HZ / 1_000_000 * REFRESH_NS / 1000;     // in clocks

    reg [15:0] left = START[15:0];      // clocks to the end of the start, then to the next refresh
    reg [3:0]  starting = 4'd10;        // commands of the start still to give: all rows closed, eight refreshes, the settings
    reg        started = 1'b0, due = 1'b0, access = 1'b0;
    reg [2:0]  step = 3'd0;
    assign mask = starting != 4'd0;

    always @(posedge clk) begin
        left <= left == 16'd1 ? REFRESH_EACH[15:0] : left - 16'd1;
        if (left == {1'b0, START[15:1]}) cke <= 1'b1;
        if (left == 16'd1) begin started <= 1'b1; due <= started; end
        command <= NOP;
        out_on <= 1'b0;
        done <= 1'b0;
        case (step)
            3'd0:
                if (started) begin
                    access <= 1'b0;
                    if (starting != 4'd0) begin
                        command <= starting == 4'd10 ? PRECHARGE : starting == 4'd1 ? MODE : REFRESH;
                        a <= starting == 4'd10 ? ALL_BANKS : SETTINGS;
                        bank <= 2'd0;
                        starting <= starting - 4'd1;
                        step <= 3'd1;
                    end else if (due) begin
                        command <= REFRESH;
                        due <= 1'b0;
                        step <= 3'd1;
                    end else if (want && !done) begin
                        command <= ACTIVE;
                        {bank, a} <= address[23:9];
                        access <= 1'b1;
                        step <= 3'd1;
                    end
                end
            3'd1: begin
                if (access) begin
                    command <= write ? WRITE : READ;
                    a <= CLOSE_AFTER | {4'd0, address[8:0]};
                    out <= data;
                    out_on <= write;
                end
                step <= 3'd2;
            end
            3'd4: begin                 // READ went out three clocks ago, and the pins took its word at the last edge
                if (access) begin got <= in; done <= 1'b1; end
                step <= 3'd0;
            end
            default: step <= step + 3'd1;
        endcase
    end
    initial begin cke = 1'b0; command = NOP; bank = 2'd0; a = 13'd0; out_on = 1'b0; done = 1'b0; got = 16'd0; out = 16'd0; end
endmodule
`default_nettype wire
