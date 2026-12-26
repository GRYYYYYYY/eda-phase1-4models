// Unsigned binary GCD. Only the state is observable while reset is asserted.
module gcd (
    input wire clk,
    input wire [31:0] req_msg,
    output wire req_rdy,
    input wire req_val,
    input wire reset,
    output wire [15:0] resp_msg,
    input wire resp_rdy,
    output wire resp_val
);
    localparam IDLE = 2'd0, CALC = 2'd1, HOLD = 2'd2;
    reg [1:0] state;
    reg [15:0] a, b;
    reg [3:0] common;

    assign req_rdy = (state == IDLE);
    assign resp_val = (state == HOLD);
    assign resp_msg = a << common;

    always @(posedge clk) begin
        if (reset)
            state <= IDLE;
        else case (state)
            IDLE: if (req_val) begin
                a <= req_msg[31:16];
                b <= req_msg[15:0];
                common <= 0;
                state <= CALC;
            end
            CALC: begin
                if (a == 0 || b == 0 || a == b) begin
                    if (a == 0) a <= b;
                    state <= HOLD;
                end else if (!a[0] && !b[0]) begin
                    a <= a >> 1;
                    b <= b >> 1;
                    common <= common + 1'b1;
                end else if (!a[0])
                    a <= a >> 1;
                else if (!b[0])
                    b <= b >> 1;
                else if (a > b)
                    a <= (a - b) >> 1;
                else
                    b <= (b - a) >> 1;
            end
            HOLD: if (resp_rdy) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
