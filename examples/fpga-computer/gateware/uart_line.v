// Sends "RAM ok " or "RAM bad" and a new line, 8 data bits, no parity, one stop bit.
`default_nettype none

module uart_line #(parameter CLOCKS = 217) (input wire clk, input wire start, input wire good, output reg tx);
    reg [7:0] letter;
    reg [3:0] n = 4'd9, bits = 4'd0;            // the letter that is sent (9: none), and which of its ten bits
    reg [7:0] left = 8'd0;                      // clocks of that bit
    always @(*)
        case (n)
            4'd0:    letter = "R";
            4'd1:    letter = "A";
            4'd2:    letter = "M";
            4'd3:    letter = " ";
            4'd4:    letter = good ? "o" : "b";
            4'd5:    letter = good ? "k" : "a";
            4'd6:    letter = good ? " " : "d";
            4'd7:    letter = 8'h0D;
            default: letter = 8'h0A;
        endcase
    wire [9:0] framed = {1'b1, letter, 1'b0};
    always @(posedge clk) begin
        tx <= n == 4'd9 || framed[bits];
        if (n == 4'd9) begin if (start) n <= 4'd0; end
        else if (left != CLOCKS - 1) left <= left + 8'd1;
        else begin
            left <= 8'd0;
            bits <= bits == 4'd9 ? 4'd0 : bits + 4'd1;
            if (bits == 4'd9) n <= n + 4'd1;
        end
    end
    initial tx = 1'b1;
endmodule
`default_nettype wire
