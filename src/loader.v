module vicarius_loader (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [3:0]  data,
    input  wire        req,
    output reg         ack,
    output reg  [23:0] instruction,
    output reg         run
);
    reg req_meta, req_sync;
    reg [2:0] count;

    always @(posedge clk) begin
        if (!rst_n) begin
            req_meta    <= 1'b0;
            req_sync    <= 1'b0;
            ack         <= 1'b0;
            instruction <= 24'd0;
            run         <= 1'b0;
            count       <= 3'd0;
        end else begin
            req_meta <= req;
            req_sync <= req_meta;
            run      <= 1'b0;

            if (req_sync != ack) begin
                ack <= req_sync;
                if (count < 3'd6) begin
                    instruction <= {data, instruction[23:4]};
                    count       <= count + 3'd1;
                end else if (count == 3'd6 && data == 4'hA) begin
                    run   <= 1'b1;
                    count <= 3'd7;
                end
            end
        end
    end
endmodule