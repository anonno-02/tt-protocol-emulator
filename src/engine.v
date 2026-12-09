module vicarius_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        write_en,
    input  wire [3:0]  write_addr,
    input  wire [23:0] write_data,
    input  wire [4:0]  program_length,
    input  wire        run,
    input  wire [1:0]  pin_in,
    output reg         tx_out,
    output reg         tx_oe
);
    reg [23:0] program_memory [0:15];
    reg        running;
    reg [4:0]  pc;
    reg [15:0] clocks_left;
    (* async_reg = "true" *) reg [1:0] pin_meta, pin_sync;

    wire [23:0] instruction = program_memory[pc[3:0]];
    wire [15:0] duration = instruction[15:0];
    wire [3:0] opcode = instruction[23:20];
    wire [2:0] pin = instruction[19:17];
    wire level = instruction[16];
    wire drive = opcode == 4'h1 && pin == 3'd0;
    wire open_drain = opcode == 4'h2 && pin == 3'd0;
    wire [4:0] branch_target = {1'b0, instruction[3:0]};
    wire branch_pin = opcode == 4'h3 && pin < 3'd2 &&
                      instruction[15:4] == 12'd0 && branch_target < program_length;

    always @(posedge clk) begin
        if (!rst_n) begin
            pin_meta <= 2'b0;
            pin_sync <= 2'b0;
        end else begin
            pin_meta <= pin_in;
            pin_sync <= pin_meta;
        end
    end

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
            end else if (pc >= program_length) begin
                running <= 1'b0;
            end else if (branch_pin) begin
                if (pin_sync[pin[0]] == level)
                    pc <= branch_target;
                else
                    pc <= pc + 5'd1;
            end else if ((drive || open_drain) && duration != 16'd0) begin
                tx_out      <= drive && level;
                tx_oe       <= drive || level;
                // The execution edge starts the first clock of the hold.
                clocks_left <= duration - 16'd1;
                pc          <= pc + 5'd1;
            end else begin
                // HALT (word zero) and invalid instructions stop execution.
                running <= 1'b0;
            end
        end
    end
endmodule
