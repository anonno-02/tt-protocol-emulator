module vicarius_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,
    input  wire [23:0] instruction,
    output reg         tx_out,
    output reg         tx_oe
);
    always @(posedge clk) begin
        if (!rst_n) begin
            tx_out <= 1'b0;
            tx_oe  <= 1'b0;
        end else if (run && instruction[23:20] == 4'h1 &&
                           instruction[19:17] == 3'd0) begin
            tx_out <= instruction[16];
            tx_oe  <= 1'b1;
        end
    end
endmodule