`timescale 1ns/1ps

// Exercise the range boundary with explicit source-cycle inputs. This check
// isolates the recorder's saturation behavior without simulating 2^32 edges.
module event_recorder_range_tb;
    reg clk = 0;
    reg rst_n = 0, run = 0;
    reg [31:0] cycle = 0;
    reg [15:0] tags = 0;
    reg cmd_valid = 0;
    reg [3:0] cmd = 0;
    wire cmd_ready, read_mode, active;
    wire [3:0] reply;
    always #8.333 clk = ~clk;

    vicarius_event_recorder dut (
        .clk(clk), .rst_n(rst_n), .run(run), .enable(1'b1),
        .cycle(cycle), .tags(tags), .cmd_valid(cmd_valid), .cmd(cmd),
        .cmd_ready(cmd_ready), .read_mode(read_mode), .reply(reply), .active(active)
    );

    task command(input [3:0] request, output [3:0] result);
        begin
            @(negedge clk); cmd = request; cmd_valid = 1;
            while (!cmd_ready) @(negedge clk);
            result = reply;
            @(negedge clk); cmd_valid = 0;
        end
    endtask

    task read_word(input [3:0] first, output [31:0] value);
        reg [3:0] nibble;
        integer i;
        begin
            command(first, nibble); value = {28'd0,nibble};
            for (i=1; i<8; i=i+1) begin
                command(4'hD, nibble);
                value[i*4 +:4] = nibble;
            end
        end
    endtask

    reg [31:0] header, last, record;
    initial begin
        repeat(3) @(negedge clk);
        rst_n=1; run=1;
        @(negedge clk); run=0; cycle=32'hfffffffe;
        @(negedge clk); cycle=32'hffffffff; tags=16'habcd;
        @(negedge clk);
        if (active) $fatal(1, "Recorder did not stop at the 32-bit range limit");
        cycle=0; tags=16'hffff; // A subsequent source edge must not create a second record.
        repeat(3) @(negedge clk);
        read_word(4'hC,header); read_word(4'hD,last); read_word(4'hD,record);
        if (header !== 32'h00010901 || last !== 32'hffffffff || record !== 32'h0001abcd)
            $fatal(1,"Invalid rollover metadata or record: %h %h %h", header,last,record);
        $display("PASS: range flag, maximum timestamp, last record and no wrap");
        $finish;
    end
    initial begin
        #100000; $fatal(1,"Host read timed out");
    end
endmodule
