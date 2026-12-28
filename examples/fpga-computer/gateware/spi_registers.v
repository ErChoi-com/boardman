// Registers on the SPI bus, mode 0, SCK up to 3 MHz: every line is looked at with clk.
//
// A command, a register's number, then data, the next register with each byte. The flash memory has the same chip select, so both hear all:
// WRITE and READ are no commands of the flash's, and after any other first byte this stays silent and lets go of MISO.
`default_nettype none

module spi_registers (
    input  wire        clk,
    input  wire        cs_n, sck, mosi,
    output wire        miso, miso_on,
    input  wire [7:0]  status,
    input  wire [15:0] bad,
    output reg  [7:0]  colour, led
);
    localparam [7:0] WRITE = 8'hA0, READ = 8'hA1;
    localparam [7:0] ID = 8'hFC, VERSION = 8'h01;
    localparam [1:0] COMMAND = 2'd0, NUMBER = 2'd1, DATA = 2'd2, NOT_OURS = 2'd3;

    reg [2:0] sck_s = 3'd0;
    reg [1:0] mosi_s = 2'd0, cs_s = 2'b11;
    always @(posedge clk) begin sck_s <= {sck_s[1:0], sck}; mosi_s <= {mosi_s[0], mosi}; cs_s <= {cs_s[0], cs_n}; end
    wire rise = sck_s[2:1] == 2'b01, fall = sck_s[2:1] == 2'b10;

    reg [1:0] at = COMMAND;
    reg       reading = 1'b0;
    reg [2:0] bits = 3'd0;
    reg [7:0] in = 8'd0, out = 8'd0, number = 8'd0;
    wire [7:0] byte_in = {in[6:0], mosi_s[1]};
    wire       byte_done = rise && bits == 3'd7;
    wire       load = fall && bits == 3'd0 && at == DATA && reading;
    assign miso = out[7];
    assign miso_on = at == DATA && reading && !cs_n;

    reg [7:0] value;
    always @(*)
        case (number)
            8'd0:    value = ID;
            8'd1:    value = VERSION;
            8'd2:    value = status;            // bit 0: the memory test is over, bit 1: it passed
            8'd3:    value = bad[7:0];          // the data lines that were wrong
            8'd4:    value = bad[15:8];
            8'd5:    value = colour;            // of the moving box: 3 bits red, 3 green, 2 blue
            8'd6:    value = led;               // bit 7: the LEDs show bits 2 to 0
            default: value = 8'h00;
        endcase

    always @(posedge clk)
        if (cs_s[1]) begin at <= COMMAND; bits <= 3'd0; out <= 8'd0; end
        else begin
            if (rise) begin in <= byte_in; bits <= bits + 3'd1; end
            if (load) out <= value;
            else if (fall) out <= {out[6:0], 1'b0};
            if (load || byte_done && at == DATA && !reading) number <= number + 8'd1;
            if (byte_done)
                case (at)
                    COMMAND: begin at <= byte_in == WRITE || byte_in == READ ? NUMBER : NOT_OURS; reading <= byte_in[0]; end
                    NUMBER:  begin at <= DATA; number <= byte_in; end
                    DATA:    if (!reading) begin
                        if (number == 8'd5) colour <= byte_in;
                        if (number == 8'd6) led <= byte_in;
                    end
                    default: ;
                endcase
        end
    initial begin colour = 8'hF4; led = 8'h00; end
endmodule
`default_nettype wire
