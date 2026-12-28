// 640 x 480 at 60 Hz from a 25 MHz pixel clock (59.5 Hz exactly), and the TFP410's twelve-wire input.
`default_nettype none

module video (
    input  wire        clk,
    input  wire [7:0]  colour,      // of the box, 3 bits red, 3 green, 2 blue
    input  wire [2:0]  strip,       // red, green, blue of the strip at the bottom
    output reg  [23:0] rgb,
    output reg         de, hs, vs,  // the syncs are low when active
    output wire        frame        // one clock at the end of each picture
);
    localparam [9:0] WIDTH = 640, HSYNC = 656, HSYNC_END = 752, CLOCKS = 800;
    localparam [9:0] HEIGHT = 480, VSYNC = 489, VSYNC_END = 491, LINES = 525;     // changes with the start of hsync, which belongs to the next line
    localparam [9:0] BOX = 64;

    reg [9:0] x = 10'd0, y = 10'd0, box = 10'd0;
    reg [6:0] in_bar = 7'd0;
    reg [2:0] bar = 3'd0;
    wire last = x == CLOCKS - 10'd1;
    assign frame = last && y == LINES - 10'd1;
    always @(posedge clk) begin
        x <= last ? 10'd0 : x + 10'd1;
        if (last) y <= frame ? 10'd0 : y + 10'd1;
        if (frame) box <= box >= WIDTH - BOX ? 10'd0 : box + 10'd1;     // one dot further in each picture
        in_bar <= last || in_bar == 7'd79 ? 7'd0 : in_bar + 7'd1;
        if (last) bar <= 3'd0;
        else if (in_bar == 7'd79) bar <= bar + 3'd1;
    end

    wire in_box = y[9:6] == 4'd2 && x >= box && x < box + BOX;
    always @(posedge clk) begin
        de <= x < WIDTH && y < HEIGHT;
        hs <= !(x >= HSYNC && x < HSYNC_END);
        if (x == HSYNC) vs <= !(y >= VSYNC && y < VSYNC_END);
        if (!(x < WIDTH && y < HEIGHT)) rgb <= 24'd0;
        else if (y >= 10'd432)          rgb <= {{8{strip[2]}}, {8{strip[1]}}, {8{strip[0]}}};
        else if (y >= 10'd384)          rgb <= {x[7:0], x[9:2], ~x[7:0]};       // slopes: every wire of the bus moves
        else if (in_box)                rgb <= {{2{colour[7:5]}}, colour[7:6], {2{colour[4:2]}}, colour[4:3], {4{colour[1:0]}}};
        else                            rgb <= {{8{!bar[1]}}, {8{!bar[2]}}, {8{!bar[0]}}};      // white, yellow, cyan, green, magenta, red, blue, black
    end
    initial begin rgb = 24'd0; de = 1'b0; hs = 1'b1; vs = 1'b1; end
endmodule

// The TFP410 with BSEL low and EDGE high (its data sheet, tables 6-1 and 6-2): the lower half of a dot at the clock's rising edge, the upper at the falling.
module dvi_out (
    input  wire clk, input wire [23:0] rgb, input wire de, input wire hs, input wire vs,
    output wire [11:0] d_pad, output wire de_pad, output wire hs_pad, output wire vs_pad, output wire clk_pad
);
    genvar i;
    generate for (i = 0; i < 12; i = i + 1) begin : d
        out_pad #(.DDR(1)) pad (.clk(clk), .high(rgb[i]), .low(rgb[i + 12]), .pad(d_pad[i]));
    end endgenerate
    out_pad de_ (.clk(clk), .high(de), .low(1'b0), .pad(de_pad));
    out_pad hs_ (.clk(clk), .high(hs), .low(1'b0), .pad(hs_pad));
    out_pad vs_ (.clk(clk), .high(vs), .low(1'b0), .pad(vs_pad));
    // the data change with both edges of clk and must stand 0.9 ns before and 1 ns after each edge of this clock: it comes some ns later
    delay #(.STEPS(8)) later (.in(clk), .out(clk_pad));
endmodule
`default_nettype wire
