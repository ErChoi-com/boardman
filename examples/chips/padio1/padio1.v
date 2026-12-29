// Made by boardman from chip.json's `blocks`. Change those and create it again; your own Verilog goes in a block of your own.
`default_nettype none
module padio1 (
    input  wire clk,
    input  wire rst_n,
    input  wire sck,
    input  wire mosi,
    output wire miso,
    input  wire cs_n,
    input  wire [8-1:0] buttons,
    input  wire left_a,
    input  wire left_b,
    input  wire right_a,
    input  wire right_b,
    output wire [4-1:0] servo,
    output wire queue_irq_n
);
    wire [6:0] address, taken_address;
    wire load, taken, write, active;
    wire [7:0] data, sent;
    reg  [7:0] value;
    host_spi host (.clk(clk), .rst_n(rst_n), .sck(sck), .mosi(mosi), .miso(miso), .cs_n(cs_n), .address(address), .load(load), .value(value),
        .taken(taken), .taken_address(taken_address), .sent(sent), .write(write), .data(data), .active(active));

    wire [8-1:0] buttons_state;
    wire [8-1:0] buttons_on;
    wire [8-1:0] buttons_off;
    wire [15:0] left_position;
    wire left_up;
    wire left_down;
    wire left_missed;
    wire left_clear = taken && taken_address == 7'd4 && sent[0];
    wire [15:0] right_position;
    wire right_up;
    wire right_down;
    wire right_missed;
    wire right_clear = taken && taken_address == 7'd7 && sent[0];
    wire guard_silent;
    wire guard_was_silent;
    wire guard_clear = taken && taken_address == 7'd8 && sent[0];
    wire [7:0] queue_next;
    wire queue_pop = taken && taken_address == 7'd14 && sent[7:0] != 0;
    wire queue_lost;
    wire queue_clear = taken && taken_address == 7'd15 && sent[0];
    reg [3:0] servo_on;
    reg [31:0] servo_width;

    inputs #(.N(8), .MS(8), .LOW(1), .HZ(12000000)) i_buttons (
        .clk(clk), .rst_n(rst_n), .in(buttons), .state(buttons_state), .on(buttons_on), .off(buttons_off));
    encoder #(.HOLD(63), .CLICK(4)) i_left (
        .clk(clk), .rst_n(rst_n), .a(left_a), .b(left_b), .position(left_position), .up(left_up), .down(left_down), .missed(left_missed), .clear(left_clear));
    encoder #(.HOLD(63), .CLICK(4)) i_right (
        .clk(clk), .rst_n(rst_n), .a(right_a), .b(right_b), .position(right_position), .up(right_up), .down(right_down), .missed(right_missed), .clear(right_clear));
    guard #(.MS(500), .HZ(12000000)) i_guard (
        .clk(clk), .rst_n(rst_n), .alive(active), .silent(guard_silent), .was_silent(guard_was_silent), .clear(guard_clear));
    servo #(.N(4), .HZ(12000000)) i_servo (
        .clk(clk), .rst_n(rst_n), .width(servo_width), .on(servo_on), .safe(guard_silent), .pulse(servo));
    events #(.DEPTH(16), .N(20)) i_queue (
        .clk(clk), .rst_n(rst_n), .happened({right_down, right_up, left_down, left_up, buttons_off[7], buttons_off[6], buttons_off[5], buttons_off[4], buttons_off[3], buttons_off[2], buttons_off[1], buttons_off[0], buttons_on[7], buttons_on[6], buttons_on[5], buttons_on[4], buttons_on[3], buttons_on[2], buttons_on[1], buttons_on[0]}), .next(queue_next), .pop(queue_pop), .lost(queue_lost), .clear(queue_clear), .irq_n(queue_irq_n));

    // the higher bytes of a value are held when its lowest is read, so that all are of one moment
    reg [7:0] held;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) held <= 8'd0;
        else if (load) case (address)
            7'd2: held <= left_position[15:8];
            7'd5: held <= right_position[15:8];
            default: ;
        endcase

    always @(*)
        case (address)
            7'd0: value = 8'd19;
            7'd1: value = buttons_state[7:0];
            7'd2: value = left_position[7:0];
            7'd3: value = held[7:0];
            7'd4: value = {7'd0, left_missed};
            7'd5: value = right_position[7:0];
            7'd6: value = held[7:0];
            7'd7: value = {7'd0, right_missed};
            7'd8: value = {7'd0, guard_was_silent};
            7'd9: value = {4'd0, servo_on[3:0]};
            7'd10: value = servo_width[7:0];
            7'd11: value = servo_width[15:8];
            7'd12: value = servo_width[23:16];
            7'd13: value = servo_width[31:24];
            7'd14: value = queue_next[7:0];
            7'd15: value = {7'd0, queue_lost};
            default: value = 8'd0;
        endcase

    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin
            servo_on <= 4'd0;
            servo_width <= {4{8'd125}};
        end else if (write) case (address)
            7'd9: servo_on[3:0] <= data[3:0];
            7'd10: servo_width[7:0] <= data;
            7'd11: servo_width[15:8] <= data;
            7'd12: servo_width[23:16] <= data;
            7'd13: servo_width[31:24] <= data;
            default: ;
        endcase

endmodule
`default_nettype wire
