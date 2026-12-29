// The FPGA computer's first design: a picture, a test of the SDRAM, and registers for the microcontroller, to show that the board works.
// The pins have the names of the board's nets; where they are is in chip.json, which pins.py writes from ../pins.json. README.md says more.
`default_nettype none

module fpga_computer (
    input  wire        CLK25,
    // the bus the FPGA was loaded over, now with the microcontroller as its master; the flash memory is still on it
    input  wire        CFG_SS, CFG_SCK, CFG_MOSI,
    inout  wire        CFG_MISO,
    output wire        FPGA_IRQ,
    input  wire        UART_RX,
    output wire        UART_TX,
    output wire        LED0, LED1, LED2,
    // SDRAM
    output wire        SD_CLK, SD_CKE, SD_CS, SD_RAS, SD_CAS, SD_WE, SD_DQML, SD_DQMH,
    output wire [1:0]  SD_BA,
    output wire [12:0] SD_A,
    inout  wire [15:0] SD_DQ,
    // TFP410
    output wire        DVI_CLK, DVI_DE, DVI_HS, DVI_VS,
    output wire [11:0] DVI_D,
    // not used yet: held in a state that does no harm
    input  wire        ULPI_CLK, ULPI_DIR, ULPI_NXT,
    input  wire [7:0]  ULPI_D,
    output wire        ULPI_STP,
    output wire        I2S_BCK, I2S_LRCK, I2S_DIN,
    output wire        CARD_CLK,
    input  wire        CARD_CMD,
    input  wire [3:0]  CARD_DAT,
    input  wire [5:0]  EXP
);
    localparam HZ = 25_000_000;
    localparam TEST_WORDS = 1024;           // how much of the SDRAM is tested from its start, a power of 2

    // ---- the SDRAM and its test
    wire        want, writing, done, tested;
    wire [23:0] address;
    wire [15:0] written, got, in, out, bad;
    wire        out_on, mask;
    sdram #(.HZ(HZ)) memory (.clk(CLK25), .want(want), .write(writing), .address(address), .data(written), .got(got), .done(done),
        .cke(SD_CKE), .command({SD_CS, SD_RAS, SD_CAS, SD_WE}), .bank(SD_BA), .a(SD_A), .mask(mask), .out(out), .out_on(out_on), .in(in));
    memtest #(.WORDS(TEST_WORDS)) test (.clk(CLK25), .want(want), .write(writing), .address(address), .data(written), .got(got), .done(done),
        .finished(tested), .bad(bad));
    genvar i;
    generate for (i = 0; i < 16; i = i + 1) begin : dq
        both_pad pad (.clk(CLK25), .on(out_on), .out(out[i]), .in(in[i]), .pad(SD_DQ[i]));
    end endgenerate
    assign {SD_DQML, SD_DQMH} = {2{mask}};
    // the SDRAM's clock rises in the middle of a clock of ours: 20 ns after its inputs change, and 20 ns before the pins take what it sends
    out_pad #(.DDR(1)) sd_clk (.clk(CLK25), .high(1'b0), .low(1'b1), .pad(SD_CLK));
    wire good = tested && bad == 16'd0;
    assign FPGA_IRQ = tested;

    // ---- the picture
    wire [7:0]  colour, led;
    wire [23:0] rgb;
    wire        de, hs, vs, frame;
    reg  [5:0]  frames = 6'd0;
    always @(posedge CLK25) if (frame) frames <= frames + 6'd1;
    video picture (.clk(CLK25), .colour(colour), .strip({tested && !good, good, !tested}), .rgb(rgb), .de(de), .hs(hs), .vs(vs), .frame(frame));
    dvi_out dvi (.clk(CLK25), .rgb(rgb), .de(de), .hs(hs), .vs(vs), .d_pad(DVI_D), .de_pad(DVI_DE), .hs_pad(DVI_HS), .vs_pad(DVI_VS), .clk_pad(DVI_CLK));

    // ---- what the microcontroller sees
    wire answer, answering;
    spi_registers registers (.clk(CLK25), .cs_n(CFG_SS), .sck(CFG_SCK), .mosi(CFG_MOSI), .miso(answer), .miso_on(answering),
        .status({6'd0, good, tested}), .bad(bad), .colour(colour), .led(led));
    assign CFG_MISO = answering ? answer : 1'bz;
    reg told = 1'b0;                        // the line goes out when the test ends, and then about once a second
    always @(posedge CLK25) told <= tested;
    uart_line #(.CLOCKS(HZ / 115_200)) serial (.clk(CLK25), .start(tested && (!told || frame && frames == 6'd0)), .good(good), .tx(UART_TX));
    assign {LED2, LED1, LED0} = led[7] ? led[2:0] : {frames[5], tested && !good, good};

    // ---- the rest: the USB chip waits while STP is high and nothing drives its data; without clocks the audio chip is silent and the card idle
    assign ULPI_STP = 1'b1;
    assign {I2S_BCK, I2S_LRCK, I2S_DIN, CARD_CLK} = 4'b0000;
endmodule
`default_nettype wire
