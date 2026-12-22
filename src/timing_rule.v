// Observe the registered instruction markers on a common core-cycle timeline.
// Status: 00 idle/pending, 01 pass, 10 early, 11 timeout.
module vicarius_timing_rule (
    input wire clk,
    input wire clear,
    input wire [15:0] tags,
    input wire [15:0] start_mask,
    input wire [15:0] stop_mask,
    input wire [23:0] minimum,
    input wire [23:0] maximum,
    output reg [1:0] status,
    output reg overlap
);
    wire enabled = (|start_mask) && (|stop_mask);
    reg start_hit, stop_hit;
    reg pending, expiry_due;
    reg [23:0] age;
    reg [1:0] decision, delayed_decision;
    reg overlap_seen, delayed_overlap;

    always @(posedge clk) begin
        if (clear || !enabled) begin
            start_hit <= 1'b0;
            stop_hit <= 1'b0;
            pending <= 1'b0;
            expiry_due <= 1'b0;
            age <= 24'd0;
            decision <= 2'd0;
            delayed_decision <= 2'd0;
            status <= 2'd0;
            overlap_seen <= 1'b0;
            delayed_overlap <= 1'b0;
            overlap <= 1'b0;
        end else begin
            // E+1: match both lanes' registered tags from edge E.
            start_hit <= |(tags & start_mask);
            stop_hit <= |(tags & stop_mask);

            // E+2: age is the current elapsed interval. Remember when the
            // maximum was reached and stop the counter before it wraps.
            if (pending) begin
                if (start_hit)
                    overlap_seen <= 1'b1;
                if (expiry_due) begin
                    pending <= 1'b0;
                    decision <= 2'd3;
                end else if (stop_hit) begin
                    pending <= 1'b0;
                    decision <= age < minimum ? 2'd2 : 2'd1;
                end else if (age == maximum) begin
                    expiry_due <= 1'b1;
                end else begin
                    age <= age + 24'd1;
                end
            end else if (start_hit) begin
                age <= 24'd1;
                expiry_due <= maximum == 0;
                pending <= !stop_hit;
                decision <= stop_hit ? (minimum == 0 ? 2'd1 : 2'd2) : 2'd0;
            end

            // E+3 and E+4: registered distribution to the engine inputs.
            delayed_decision <= decision;
            status <= delayed_decision;
            delayed_overlap <= overlap_seen;
            overlap <= delayed_overlap;
        end
    end
endmodule
