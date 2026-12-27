// The cells of an ECP5, as they stand in the netlist nextpnr writes of a placed and wired design. Used by kicad_mcp/silicon/fpga_families.py,
// which gives every open input its level first, and says which of a slice's two cells is the UPPER one.

// A table of four inputs, half of an adder of two bits, or 16 bits of RAM; and the multiplexer that joins two of them, or two joined pairs
module TRELLIS_COMB #(
    parameter MODE = "LOGIC", INITVAL = 16'h0000, CCU2_INJECT1 = "NO", WREMUX = "WRE", WCKMUX = "WCK", UPPER = 0
) (
    input wire A, input wire B, input wire C, input wire D, input wire M, input wire FCI, input wire F1, input wire FXA, input wire FXB,
    input wire WD, input wire WAD0, input wire WAD1, input wire WAD2, input wire WAD3, input wire WRE, input wire WCK, input wire DI0, input wire DI1,
    output wire F, output wire FCO, output wire OFX
);
    localparam [15:0] INIT = INITVAL;
    generate
        if (MODE == "DPRAM") begin
            // the bits lie in the order of the table's inputs, which the address reaches as D, B, C, A
            reg [15:0] bits = INIT;
            wire clock = WCKMUX == "INV" ? ~WCK : WCK, write = WREMUX == "INV" ? ~WRE : WREMUX == "1" ? 1'b1 : WREMUX == "0" ? 1'b0 : WRE;
            always @(posedge clock) if (write) bits[{WAD0, WAD2, WAD1, WAD3}] <= WD;
            assign F = bits[{D, C, B, A}];
            assign FCO = 1'b0;
        end else if (MODE == "CCU2") begin
            wire half = INIT[{D, C, B, A}], start = INIT[{2'b00, B, A}];
            assign F = CCU2_INJECT1 == "YES" ? half : half ^ FCI;
            assign FCO = half ? FCI : CCU2_INJECT1 != "YES" & start;
        end else if (MODE == "LOGIC" || MODE == "RAMW_BLOCK") begin
            assign F = INIT[{D, C, B, A}];
            assign FCO = 1'b0;
        end else $error("a logic cell in the mode %s", MODE);
    endgenerate
    assign OFX = UPPER ? (M ? FXB : FXA) : (M ? F1 : F);
endmodule

// The way of the RAM's address and data to the cells that hold it
module TRELLIS_RAMW (
    input wire A0, input wire B0, input wire C0, input wire D0, input wire A1, input wire B1, input wire C1, input wire D1,
    output wire WDO0, output wire WDO1, output wire WDO2, output wire WDO3, output wire WADO0, output wire WADO1, output wire WADO2, output wire WADO3
);
    assign {WADO3, WADO2, WADO1, WADO0} = {A0, C0, B0, D0};
    assign {WDO3, WDO2, WDO1, WDO0} = {B1, D1, A1, C1};
endmodule

module TRELLIS_FF #(
    parameter GSR = "DISABLED", CEMUX = "1", CLKMUX = "CLK", LSRMUX = "LSR", SRMODE = "LSR_OVER_CE", REGSET = "RESET", SD = "0", LSRMODE = "LSR"
) (
    input wire CLK, input wire LSR, input wire CE, input wire DI, input wire M, output reg Q
);
    localparam START = REGSET == "SET";
    wire clock = CLKMUX == "INV" ? ~CLK : CLK, reset = LSRMUX == "INV" ? ~LSR : LSR, next = SD == "1" ? DI : M;
    wire enable = CEMUX == "1" ? 1'b1 : CEMUX == "0" ? 1'b0 : CEMUX == "INV" ? ~CE : CE;
    initial Q = START;
    generate
        if (LSRMODE != "LSR" || GSR != "DISABLED") $error("a register that is loaded by its reset, or reset by the FPGA's global one");
        if (SRMODE == "ASYNC") begin
            always @(posedge clock or posedge reset) if (reset) Q <= START; else if (enable) Q <= next;
        end else if (SRMODE == "CE_OVER_LSR") begin
            always @(posedge clock) if (enable) Q <= reset ? START : next;
        end else begin
            always @(posedge clock) if (reset) Q <= START; else if (enable) Q <= next;
        end
    endgenerate
endmodule

module TRELLIS_IO #(parameter DIR = "INPUT", DATAMUX_ODDR = "PADDO", DATAMUX_MDDR = "PADDO") (
    inout wire B, input wire I, input wire T, input wire IOLDO, input wire IOLTO, output wire O
);
    generate
        if (DIR == "INPUT") assign O = B;
        else if (DIR == "OUTPUT") assign B = T ? 1'bz : I;
        else $error("a pin of both ways");
    endgenerate
endmodule

module DCCA (input wire CLKI, input wire CE, output wire CLKO);     // a clock's way onto a global line
    assign CLKO = CLKI;
endmodule

module GND (output wire F);
    assign F = 1'b0;
endmodule

module VCC (output wire F);
    assign F = 1'b1;
endmodule

// One side's word in a row of a RAM block. A narrow one is a part of the row, and the address says which; of 18 or 36 bits every 9 are written only
// when their address line is 1
module ecp5_ram_word #(parameter WIDTH = 18, THROUGH = 0) (
    input wire [13:0] at, input wire [17:0] data, input wire [17:0] row, input wire write, output wire [17:0] written, output wire [17:0] read
);
    wire [17:0] shown = write && THROUGH ? written : row;
    wire [8:0]  half = at[3] ? shown[17:9] : shown[8:0];
    genvar i;
    generate
        for (i = 0; i < 18; i = i + 1) begin : bits
            wire mine = WIDTH >= 18 ? at[i / 9] : at[3] == i / 9 && (WIDTH == 9 || (i % 9 != 8 && at[2:0] / WIDTH == i % 9 / WIDTH));
            assign written[i] = mine ? data[WIDTH >= 18 ? i : WIDTH == 9 ? i % 9 : i % 9 % WIDTH] : row[i];
        end
    endgenerate
    assign read = WIDTH >= 18 ? shown : WIDTH == 9 ? half : (half >> (at[2:0] & ~(WIDTH - 1))) & ((1 << WIDTH) - 1);
endmodule

// A RAM block of 1024 words of 18 bits, or 2048 of 9 down to 16384 of 1, with two sides that can both read and write. With side A as 512 words of
// 36 bits, A only writes, the upper half of it from side B's data lines, and B only reads
module DP16KD #(
    parameter DATA_WIDTH_A = 18, DATA_WIDTH_B = 18, REGMODE_A = "NOREG", REGMODE_B = "NOREG", RESETMODE = "SYNC", ASYNC_RESET_RELEASE = "SYNC",
              CSDECODE_A = "0b000", CSDECODE_B = "0b000", WRITEMODE_A = "NORMAL", WRITEMODE_B = "NORMAL", GSR = "DISABLED", WID = 0,
              CLKAMUX = "CLKA", CLKBMUX = "CLKB", WEAMUX = "WEA", WEBMUX = "WEB", CEAMUX = "CEA", CEBMUX = "CEB", RSTAMUX = "RSTA", RSTBMUX = "RSTB",
              OCEAMUX = "OCEA", OCEBMUX = "OCEB",
              CSA0MUX = "INV", CSA1MUX = "INV", CSA2MUX = "INV", CSB0MUX = "INV", CSB1MUX = "INV", CSB2MUX = "INV",
              ADA0MUX = "0", ADA1MUX = "0", ADA2MUX = "0", ADA3MUX = "0", ADA4MUX = "0", ADA5MUX = "0", ADA6MUX = "0", ADA7MUX =
              "0", ADA8MUX = "0", ADA9MUX = "0", ADA10MUX = "0", ADA11MUX = "0", ADA12MUX = "0", ADA13MUX = "0", ADB0MUX = "0",
              ADB1MUX = "0", ADB2MUX = "0", ADB3MUX = "0", ADB4MUX = "0", ADB5MUX = "0", ADB6MUX = "0", ADB7MUX = "0", ADB8MUX =
              "0", ADB9MUX = "0", ADB10MUX = "0", ADB11MUX = "0", ADB12MUX = "0", ADB13MUX = "0", DIA0MUX = "0", DIA1MUX = "0",
              DIA2MUX = "0", DIA3MUX = "0", DIA4MUX = "0", DIA5MUX = "0", DIA6MUX = "0", DIA7MUX = "0", DIA8MUX = "0", DIA9MUX =
              "0", DIA10MUX = "0", DIA11MUX = "0", DIA12MUX = "0", DIA13MUX = "0", DIA14MUX = "0", DIA15MUX = "0", DIA16MUX = "0",
              DIA17MUX = "0", DIB0MUX = "0", DIB1MUX = "0", DIB2MUX = "0", DIB3MUX = "0", DIB4MUX = "0", DIB5MUX = "0", DIB6MUX =
              "0", DIB7MUX = "0", DIB8MUX = "0", DIB9MUX = "0", DIB10MUX = "0", DIB11MUX = "0", DIB12MUX = "0", DIB13MUX = "0",
              DIB14MUX = "0", DIB15MUX = "0", DIB16MUX = "0", DIB17MUX = "0",
    parameter [319:0]
              INITVAL_00 = 0, INITVAL_01 = 0, INITVAL_02 = 0, INITVAL_03 = 0, INITVAL_04 = 0, INITVAL_05 = 0, INITVAL_06 = 0,
              INITVAL_07 = 0, INITVAL_08 = 0, INITVAL_09 = 0, INITVAL_0A = 0, INITVAL_0B = 0, INITVAL_0C = 0, INITVAL_0D = 0,
              INITVAL_0E = 0, INITVAL_0F = 0, INITVAL_10 = 0, INITVAL_11 = 0, INITVAL_12 = 0, INITVAL_13 = 0, INITVAL_14 = 0,
              INITVAL_15 = 0, INITVAL_16 = 0, INITVAL_17 = 0, INITVAL_18 = 0, INITVAL_19 = 0, INITVAL_1A = 0, INITVAL_1B = 0,
              INITVAL_1C = 0, INITVAL_1D = 0, INITVAL_1E = 0, INITVAL_1F = 0, INITVAL_20 = 0, INITVAL_21 = 0, INITVAL_22 = 0,
              INITVAL_23 = 0, INITVAL_24 = 0, INITVAL_25 = 0, INITVAL_26 = 0, INITVAL_27 = 0, INITVAL_28 = 0, INITVAL_29 = 0,
              INITVAL_2A = 0, INITVAL_2B = 0, INITVAL_2C = 0, INITVAL_2D = 0, INITVAL_2E = 0, INITVAL_2F = 0, INITVAL_30 = 0,
              INITVAL_31 = 0, INITVAL_32 = 0, INITVAL_33 = 0, INITVAL_34 = 0, INITVAL_35 = 0, INITVAL_36 = 0, INITVAL_37 = 0,
              INITVAL_38 = 0, INITVAL_39 = 0, INITVAL_3A = 0, INITVAL_3B = 0, INITVAL_3C = 0, INITVAL_3D = 0, INITVAL_3E = 0,
              INITVAL_3F = 0
) (
    input wire CEA, input wire OCEA, input wire CLKA, input wire WEA, input wire RSTA, input wire CEB, input wire OCEB, input wire CLKB, input
    wire WEB, input wire RSTB, input wire CSA0, input wire CSA1, input wire CSA2, input wire CSB0, input wire CSB1, input wire CSB2, input
    wire DIA0, input wire DIA1, input wire DIA2, input wire DIA3, input wire DIA4, input wire DIA5, input wire DIA6, input wire DIA7, input
    wire DIA8, input wire DIA9, input wire DIA10, input wire DIA11, input wire DIA12, input wire DIA13, input wire DIA14, input wire DIA15,
    input wire DIA16, input wire DIA17, input wire ADA0, input wire ADA1, input wire ADA2, input wire ADA3, input wire ADA4, input wire ADA5,
    input wire ADA6, input wire ADA7, input wire ADA8, input wire ADA9, input wire ADA10, input wire ADA11, input wire ADA12, input wire
    ADA13, input wire DIB0, input wire DIB1, input wire DIB2, input wire DIB3, input wire DIB4, input wire DIB5, input wire DIB6, input wire
    DIB7, input wire DIB8, input wire DIB9, input wire DIB10, input wire DIB11, input wire DIB12, input wire DIB13, input wire DIB14, input
    wire DIB15, input wire DIB16, input wire DIB17, input wire ADB0, input wire ADB1, input wire ADB2, input wire ADB3, input wire ADB4, input
    wire ADB5, input wire ADB6, input wire ADB7, input wire ADB8, input wire ADB9, input wire ADB10, input wire ADB11, input wire ADB12, input
    wire ADB13, output wire DOA0, output wire DOA1, output wire DOA2, output wire DOA3, output wire DOA4, output wire DOA5, output wire DOA6,
    output wire DOA7, output wire DOA8, output wire DOA9, output wire DOA10, output wire DOA11, output wire DOA12, output wire DOA13, output
    wire DOA14, output wire DOA15, output wire DOA16, output wire DOA17, output wire DOB0, output wire DOB1, output wire DOB2, output wire
    DOB3, output wire DOB4, output wire DOB5, output wire DOB6, output wire DOB7, output wire DOB8, output wire DOB9, output wire DOB10,
    output wire DOB11, output wire DOB12, output wire DOB13, output wire DOB14, output wire DOB15, output wire DOB16, output wire DOB17
);
    localparam WIDE = DATA_WIDTH_A == 36;
    localparam [20479:0] INIT = {INITVAL_3F, INITVAL_3E, INITVAL_3D, INITVAL_3C, INITVAL_3B, INITVAL_3A, INITVAL_39, INITVAL_38, INITVAL_37, INITVAL_36,
        INITVAL_35, INITVAL_34, INITVAL_33, INITVAL_32, INITVAL_31, INITVAL_30, INITVAL_2F, INITVAL_2E, INITVAL_2D, INITVAL_2C,
        INITVAL_2B, INITVAL_2A, INITVAL_29, INITVAL_28, INITVAL_27, INITVAL_26, INITVAL_25, INITVAL_24, INITVAL_23, INITVAL_22,
        INITVAL_21, INITVAL_20, INITVAL_1F, INITVAL_1E, INITVAL_1D, INITVAL_1C, INITVAL_1B, INITVAL_1A, INITVAL_19, INITVAL_18,
        INITVAL_17, INITVAL_16, INITVAL_15, INITVAL_14, INITVAL_13, INITVAL_12, INITVAL_11, INITVAL_10, INITVAL_0F, INITVAL_0E,
        INITVAL_0D, INITVAL_0C, INITVAL_0B, INITVAL_0A, INITVAL_09, INITVAL_08, INITVAL_07, INITVAL_06, INITVAL_05, INITVAL_04,
        INITVAL_03, INITVAL_02, INITVAL_01, INITVAL_00};
    generate
        if (REGMODE_A != "NOREG" || REGMODE_B != "NOREG") $error("a RAM block with an output register");
        if (CSDECODE_A != "0b000" || CSDECODE_B != "0b000" || CSA0MUX != "INV" || CSA1MUX != "INV" || CSA2MUX != "INV"
            || CSB0MUX != "INV" || CSB1MUX != "INV" || CSB2MUX != "INV") $error("a RAM block with a chip select");
    endgenerate

    reg [17:0] rows[0:1023];
    reg [17:0] outa, outb, highest;
    integer i;
    initial begin
        for (i = 0; i < 1024; i = i + 1) rows[i] = INIT[20 * i +: 18];
        {outa, outb, highest} = 54'd0;
    end

    wire [13:0] ada = {ADA13, ADA12, ADA11, ADA10, ADA9, ADA8, ADA7, ADA6, ADA5, ADA4, ADA3, ADA2, ADA1, ADA0}, adb = {ADB13, ADB12, ADB11, ADB10, ADB9, ADB8, ADB7, ADB6, ADB5, ADB4, ADB3, ADB2, ADB1, ADB0};
    wire [17:0] dia = {DIA17, DIA16, DIA15, DIA14, DIA13, DIA12, DIA11, DIA10, DIA9, DIA8, DIA7, DIA6, DIA5, DIA4, DIA3, DIA2, DIA1, DIA0}, dib = {DIB17, DIB16, DIB15, DIB14, DIB13, DIB12, DIB11, DIB10, DIB9, DIB8, DIB7, DIB6, DIB5, DIB4, DIB3, DIB2, DIB1, DIB0};
    wire clka = CLKAMUX == "INV" ? ~CLKA : CLKA, clkb = CLKBMUX == "INV" ? ~CLKB : CLKB;
    wire rsta = RSTAMUX == "INV" ? ~RSTA : RSTA, rstb = RSTBMUX == "INV" ? ~RSTB : RSTB;
    wire cea = CEAMUX == "INV" ? ~CEA : CEA, ceb = CEBMUX == "INV" ? ~CEB : CEB;
    wire wea = cea & (WIDE | (WEAMUX == "INV" ? ~WEA : WEA)) & ~(rsta & RESETMODE == "SYNC");
    wire web = ceb & !WIDE & (WEBMUX == "INV" ? ~WEB : WEB) & ~(rstb & RESETMODE == "SYNC");

    wire [17:0] olda = rows[{ada[13:5], WIDE ? 1'b0 : ada[4]}], oldb = rows[{adb[13:5], DATA_WIDTH_B == 36 ? 1'b0 : adb[4]}], highb = rows[{adb[13:5], 1'b1}];
    wire [17:0] newa, newb, nexta, nextb;
    ecp5_ram_word #(DATA_WIDTH_A, WRITEMODE_A == "WRITETHROUGH") worda (ada, dia, olda, wea, newa, nexta);
    ecp5_ram_word #(DATA_WIDTH_B, WRITEMODE_B == "WRITETHROUGH") wordb (adb, dib, oldb, web, newb, nextb);
    always @(posedge clka) if (wea) begin
        rows[{ada[13:5], WIDE ? 1'b0 : ada[4]}] <= newa;
        if (WIDE) rows[{ada[13:5], 1'b1}] <= rows[{ada[13:5], 1'b1}] & ~{{9{ADA3}}, {9{ADA2}}} | dib & {{9{ADA3}}, {9{ADA2}}};
    end
    always @(posedge clkb) if (web) rows[adb[13:4]] <= newb;

    wire reada = cea & (!wea | WRITEMODE_A != "NORMAL"), readb = ceb & (!web | WRITEMODE_B != "NORMAL");
    generate
        if (RESETMODE == "ASYNC") begin
            always @(posedge clka or posedge rsta) if (rsta) outa <= 18'd0; else if (reada) outa <= nexta;
            always @(posedge clkb or posedge rstb) if (rstb) {highest, outb} <= 36'd0; else if (readb) {highest, outb} <= {highb, nextb};
        end else begin
            always @(posedge clka) if (rsta) outa <= 18'd0; else if (reada) outa <= nexta;
            always @(posedge clkb) if (rstb) {highest, outb} <= 36'd0; else if (readb) {highest, outb} <= {highb, nextb};
        end
    endgenerate
    assign {DOA17, DOA16, DOA15, DOA14, DOA13, DOA12, DOA11, DOA10, DOA9, DOA8, DOA7, DOA6, DOA5, DOA4, DOA3, DOA2, DOA1, DOA0} = WIDE ? outb : outa;
    assign {DOB17, DOB16, DOB15, DOB14, DOB13, DOB12, DOB11, DOB10, DOB9, DOB8, DOB7, DOB6, DOB5, DOB4, DOB3, DOB2, DOB1, DOB0} = DATA_WIDTH_B == 36 ? highest : outb;
endmodule
