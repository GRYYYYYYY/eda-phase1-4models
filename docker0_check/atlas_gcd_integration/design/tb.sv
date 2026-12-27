`timescale 1ns/1ps
module tb;
    reg clk = 0, reset = 1, req_val = 0, resp_rdy = 0;
    reg [31:0] req_msg = 0;
    wire req_rdy, resp_val;
    wire [15:0] resp_msg;
    integer tests = 0, max_latency = 0, seed = 20261225, i;
    reg [31:0] sample;

    gcd dut(.*);
    always #10 clk = ~clk;

    function automatic [15:0] reference(input [15:0] x, y);
        reg [15:0] t;
        begin
            while (y != 0) begin
                t = x % y;
                x = y;
                y = t;
            end
            reference = x;
        end
    endfunction

    // Drive and check half a cycle away from the sampling edge.
    task automatic idle;
        if (req_rdy !== 1 || resp_val !== 0) $fatal(1, "expected idle");
    endtask
    task automatic send(input [15:0] x, y);
        begin
            idle();
            req_msg = {x,y};
            req_val = 1;
            #2; idle();
            @(negedge clk);
            req_msg = ~req_msg;
            if (req_rdy !== 0) $fatal(1, "reaccepted while busy");
        end
    endtask
    task automatic check(input [15:0] x, y, input integer stall);
        integer latency;
        reg [15:0] expected;
        begin
            expected = reference(x,y);
            resp_rdy = (stall == 0);
            send(x,y);
            latency = 1;
            while (resp_val === 0) begin
                if (req_rdy !== 0 || latency >= 131072) $fatal(1, "progress/ready");
                @(negedge clk);
                latency = latency + 1;
            end
            if (latency > max_latency) max_latency = latency;
            repeat (stall) begin
                if (resp_val !== 1 || resp_msg !== expected || req_rdy !== 0)
                    $fatal(1, "unstable response");
                @(negedge clk);
            end
            resp_rdy = 1;
            #2;
            if (resp_val !== 1 || req_rdy !== 0 || resp_msg !== expected)
                $fatal(1, "gcd(%0d,%0d) got %0d expected %0d", x,y,resp_msg,expected);
            @(negedge clk);
            req_val = 0;
            resp_rdy = 0;
            idle();
            tests = tests + 1;
        end
    endtask
    task automatic abort_request(input integer stalled);
        begin
            send(17711,28657);
            if (stalled) begin
                while (resp_val === 0) @(negedge clk);
                if (resp_val !== 1 || resp_msg !== 1) $fatal(1,"missing stalled result");
            end else if (resp_val !== 0) $fatal(1,"expected computation");
            reset = 1;
            resp_rdy = 1;
            #2;
            if (resp_val !== stalled[0] || req_rdy !== 0) $fatal(1,"reset was asynchronous");
            @(negedge clk);
            req_val = 0;
            resp_rdy = 0;
            reset = 0;
            idle();
        end
    endtask

    initial begin
        repeat (2) @(negedge clk);
        reset = 0;
        check(1071,462,0);
        check(462,1071,5);
        abort_request(0);
        check(48,18,2);
        abort_request(1);
        repeat (8) begin @(negedge clk); idle(); end
        check(252,105,0); check(1769,551,0); check(13,17,1);
        check(12,8,0); check(0,0,0); check(7,0,4); check(0,9,3);
        check(1,1,1); check(1,4096,0); check(65535,65535,0);
        check(65535,21845,0); check(65535,1,0); check(1,65535,0);
        check(32768,16384,16); check(65535,0,0); check(0,65535,0);
        check(46368,28657,3);
        for (i = 0; i < 108; i = i + 1) begin
            sample = $random(seed);
            check(sample[31:16],sample[15:0],i % 5);
        end
        $display("PASS transactions=%0d reset_aborts=2 max_latency=%0d",tests,max_latency);
        $finish;
    end
    initial #4000000 $fatal(1,"simulation timeout");
endmodule
