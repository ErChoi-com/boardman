// A RAM block of an iCE40, as it stands in the Verilog that IceStorm reads out of a bitstream: 256 words of 16 bits with a mask, or
// 512 of 8, 1024 of 4, 2048 of 2 (modes 1 to 3), one side to write and one to read. Used by kicad_mcp/silicon/fpga.py.
module SB_RAM40_4K #(
    parameter WRITE_MODE = 0, READ_MODE = 0,
    parameter [255:0] INIT_0 = 0, INIT_1 = 0, INIT_2 = 0, INIT_3 = 0, INIT_4 = 0, INIT_5 = 0, INIT_6 = 0, INIT_7 = 0,
                      INIT_8 = 0, INIT_9 = 0, INIT_A = 0, INIT_B = 0, INIT_C = 0, INIT_D = 0, INIT_E = 0, INIT_F = 0
) (
    output wire [15:0] RDATA, input wire RCLK, input wire RCLKE, input wire RE, input wire [10:0] RADDR,
    input wire WCLK, input wire WCLKE, input wire WE, input wire [10:0] WADDR, input wire [15:0] MASK, input wire [15:0] WDATA
);
    localparam [4095:0] INIT = {INIT_F, INIT_E, INIT_D, INIT_C, INIT_B, INIT_A, INIT_9, INIT_8,
                                INIT_7, INIT_6, INIT_5, INIT_4, INIT_3, INIT_2, INIT_1, INIT_0};
    // a narrow word is every WS-th bit of the row, from the one the address above bit 7 says; its data are on one line of each group
    localparam WS = 1 << WRITE_MODE, RS = 1 << READ_MODE, WLINE = WS > 1 ? WS / 2 - 1 : 0, RLINE = RS > 1 ? RS / 2 - 1 : 0;

    reg [15:0] rows[0:255], row;
    reg [2:0]  which;
    integer i;
    initial begin
        for (i = 0; i < 256; i = i + 1) rows[i] = INIT[16 * i +: 16];
        row = 16'd0;
        which = 3'd0;
    end

    wire [15:0] keep, data;
    genvar b;
    generate
        for (b = 0; b < 16; b = b + 1) begin : bits
            assign keep[b] = WRITE_MODE == 0 ? MASK[b] : (WADDR[10:8] & (WS - 1)) != b % WS;
            assign data[b] = WDATA[b / WS * WS + WLINE];
            if (b % RS == RLINE) assign RDATA[b] = row[(b / RS * RS) + (which & (RS - 1))];
            else                 assign RDATA[b] = 1'b0;
        end
    endgenerate
    always @(posedge WCLK) if (WE && WCLKE) rows[WADDR[7:0]] <= rows[WADDR[7:0]] & keep | data & ~keep;
    always @(posedge RCLK) if (RE && RCLKE) begin row <= rows[RADDR[7:0]]; which <= RADDR[10:8]; end
endmodule
