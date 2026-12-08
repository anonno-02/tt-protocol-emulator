module vicarius_loader (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [3:0]  data,
    input  wire        req,
    output reg         ack,
    output wire        write_en,
    output reg  [3:0]  write_addr,
    output wire [23:0] write_data,
    output reg  [4:0]  program_length,
    output reg         run
);
    localparam [2:0] LENGTH_LOW  = 3'd0,
                     LENGTH_HIGH = 3'd1,
                     LOAD_WORDS  = 3'd2,
                     WAIT_RUN    = 3'd3,
                     LOCKED      = 3'd4;

    reg [2:0] state;
    reg req_meta, req_sync;
    reg [3:0] length_low;
    reg [2:0] nibble_index;
    reg [19:0] word_shift;

    // The host holds data stable until acknowledgment. Only req is synchronized.
    wire received = req_sync != ack;
    wire [7:0] requested_length = {data, length_low};
    assign write_data = {data, word_shift};
    assign write_en = rst_n && received && state == LOAD_WORDS && nibble_index == 3'd5;

    always @(posedge clk) begin
        if (!rst_n) begin
            req_meta       <= 1'b0;
            req_sync       <= 1'b0;
            ack            <= 1'b0;
            run            <= 1'b0;
            state          <= LENGTH_LOW;
            length_low     <= 4'd0;
            nibble_index   <= 3'd0;
            word_shift     <= 20'd0;
            write_addr     <= 4'd0;
            program_length <= 5'd0;
        end else begin
            req_meta <= req;
            req_sync <= req_meta;
            run      <= 1'b0;

            if (received) begin
                ack <= req_sync;
                case (state)
                    LENGTH_LOW: begin
                        length_low <= data;
                        state      <= LENGTH_HIGH;
                    end
                    LENGTH_HIGH: begin
                        if (requested_length >= 8'd1 && requested_length <= 8'd16) begin
                            program_length <= requested_length[4:0];
                            state          <= LOAD_WORDS;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    LOAD_WORDS: begin
                        if (nibble_index == 3'd5) begin
                            nibble_index <= 3'd0;
                            if ({1'b0, write_addr} == program_length - 5'd1)
                                state <= WAIT_RUN;
                            else
                                write_addr <= write_addr + 4'd1;
                        end else begin
                            word_shift   <= {data, word_shift[19:4]};
                            nibble_index <= nibble_index + 3'd1;
                        end
                    end
                    WAIT_RUN: begin
                        if (data == 4'hA) begin
                            run   <= 1'b1;
                            state <= LOCKED;
                        end
                    end
                    default: state <= LOCKED;
                endcase
            end
        end
    end
endmodule
