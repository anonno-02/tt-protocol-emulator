`timescale 1ns/1ps

// Standalone natural-cycle check of the largest 24-bit deadline.
// Both rules start together. Rule A stops at the maximum, B times out one
// cycle later. No hierarchical forcing or shortcut through the counter.
module timing_rule_max_tb;
    reg clk = 0;
    reg clear = 1;
    reg [15:0] tags = 0;
    wire [1:0] pass_status, timeout_status;
    wire pass_overlap, timeout_overlap;
    always #8.333 clk = ~clk;

    vicarius_timing_rule pass_rule (
        .clk(clk), .clear(clear), .tags(tags),
        .start_mask(16'h0001), .stop_mask(16'h0002),
        .minimum(24'hffffff), .maximum(24'hffffff),
        .status(pass_status), .overlap(pass_overlap)
    );
    vicarius_timing_rule timeout_rule (
        .clk(clk), .clear(clear), .tags(tags),
        .start_mask(16'h0001), .stop_mask(16'h0004),
        .minimum(24'd0), .maximum(24'hffffff),
        .status(timeout_status), .overlap(timeout_overlap)
    );

    initial begin
        repeat (2) @(negedge clk);
        clear = 0;
        tags = 1;
        @(negedge clk);
        tags = 0;
        repeat (16777214) @(negedge clk);
        tags = 2; // sampled at start + 0xffffff
        @(negedge clk);
        tags = 0;
        repeat (2) @(negedge clk);
        if (pass_status !== 0 || timeout_status !== 0) $fatal(1, "Premature verdict");
        @(negedge clk);
        if (pass_status !== 1 || timeout_status !== 0) $fatal(1, "Maximum boundary");
        @(negedge clk);
        if (pass_status !== 1 || timeout_status !== 3) $fatal(1, "Maximum timeout");
        if (pass_overlap || timeout_overlap) $fatal(1, "Unexpected overlap");
        $display("PASS: natural 0xffffff boundary and next-cycle timeout");
        $finish;
    end
endmodule
