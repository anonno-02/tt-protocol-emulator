module vicarius_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        write_en,
    input  wire [3:0]  write_addr,
    input  wire [23:0] write_data,
    input  wire [4:0]  program_length,
    input  wire        run,
    output reg         tx_out,
    output reg         tx_oe
);
    reg [23:0] program_memory [0:15];
    reg        running;
    reg [4:0]  pc;
    reg [15:0] clocks_left;

    wire [23:0] instruction = program_memory[pc[3:0]];
    wire [15:0] duration = instruction[15:0];
    wire drive = instruction[23:20] == 4'h1 && instruction[19:17] == 3'd0;

    // Only a complete uploaded program can start, so memory needs no reset.
    always @(posedge clk) begin
        if (write_en)
            program_memory[write_addr] <= write_data;
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            tx_out      <= 1'b0;
            tx_oe       <= 1'b0;
            running     <= 1'b0;
            pc          <= 5'd0;
            clocks_left <= 16'd0;
        end else if (run) begin
            running     <= 1'b1;
            pc          <= 5'd0;
            clocks_left <= 16'd0;
        end else if (running) begin
            if (clocks_left != 16'd0) begin
                clocks_left <= clocks_left - 16'd1;
            end else if (pc < program_length && drive && duration != 16'd0) begin
                tx_out      <= instruction[16];
                tx_oe       <= 1'b1;
                // The execution edge starts the first clock of the hold.
                clocks_left <= duration - 16'd1;
                pc          <= pc + 5'd1;
            end else begin
                // HALT (word zero), invalid instructions, and end of program stop execution.
                running <= 1'b0;
            end
        end
    end
endmodule
