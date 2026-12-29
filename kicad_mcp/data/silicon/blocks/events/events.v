// What happened, in the order it happened: a queue of numbers, so that the microcontroller can look when it has time. Source i is number i + 1,
// and 0 means that the queue is empty. One goes in with each clock: of those that wait for that, the lowest goes first.
`default_nettype none
module events #(
    parameter N = 4,                // sources
    parameter DEPTH = 8             // events that wait: a power of 2
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [N-1:0] happened,   // each for one clock
    output wire [7:0]   next,
    input  wire         pop,
    output reg          lost,       // events came while the queue was full. Stays until clear
    input  wire         clear,
    output wire         irq_n       // low while something waits
);
    localparam integer W = $clog2(DEPTH);
    reg [N-1:0] waiting;            // happened, and not in the queue yet
    reg [7:0]   queue [0:DEPTH-1];
    reg [W:0]   put, got;           // one bit more than the place, to tell full from empty
    wire empty = put == got, full = put == {~got[W], got[W-1:0]};
    reg [7:0]   first;
    reg [N-1:0] is_first;
    integer i;
    always @(*) begin
        first = 8'd0; is_first = 0;
        for (i = N - 1; i >= 0; i = i - 1)
            if (waiting[i]) begin first = 8'(i + 1); is_first = 0; is_first[i] = 1'b1; end
    end
    wire push = |waiting && !full;
    wire [N-1:0] left = waiting & ~(push ? is_first : {N{1'b0}});
    // Those that wait outside have no order among them. So while one finds no place, nothing newer may join them: it is lost, and told
    reg  jam;
    wire stuck = jam || (full && |waiting);
    assign next = empty ? 8'd0 : queue[got[W-1:0]];
    assign irq_n = empty;
    always @(posedge clk or negedge rst_n)
        if (!rst_n) begin waiting <= 0; jam <= 1'b0; put <= 0; got <= 0; lost <= 1'b0; end
        else begin
            waiting <= left | (stuck ? {N{1'b0}} : happened);
            lost <= |(happened & (stuck ? {N{1'b1}} : left)) || (lost && !clear);
            jam <= stuck && |left;
            if (push) put <= put + 1'b1;
            if (pop && !empty) got <= got + 1'b1;
        end
    always @(posedge clk) if (push) queue[put[W-1:0]] <= first;       // no reset: nothing is read that wasn't written
endmodule
`default_nettype wire
