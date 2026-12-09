module vicarius_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        write_en,
    input  wire [6:0]  write_addr,
    input  wire [23:0] write_data,
    input  wire [7:0]  program_length,
    input  wire        run,
    input  wire [1:0]  pin_in,
    output reg         tx_out,
    output reg         tx_oe
);
    reg [23:0] program_memory [0:127];
    reg        running;
    reg [7:0]  pc;
    reg [15:0] clocks_left;
    (* async_reg = "true" *) reg [1:0] pin_meta, pin_sync;
    reg [1:0] pin_previous;
    reg [7:0] shift_byte;
    reg [2:0] bit_index;
    reg [7:0] scratch [0:7];
    integer scratch_index;
    reg [7:0] return_pc;
    reg       return_valid;
    reg [27:0] elapsed_clocks;
    reg [15:0] timer_deadline;
    reg        elapsed_match;

    wire [23:0] instruction = program_memory[pc[6:0]];
    wire [15:0] duration = instruction[15:0];
    wire [3:0] opcode = instruction[23:20];
    wire [2:0] pin = instruction[19:17];
    wire level = instruction[16];
    wire drive = opcode == 4'h1 && pin == 3'd0;
    wire open_drain = opcode == 4'h2 && pin == 3'd0;
    wire short_eq = opcode == 4'h7 && !instruction[19];
    wire [7:0] branch_target = opcode == 4'h6 ? {4'b0, instruction[3:0]} :
                               short_eq ? {2'b0, instruction[5:0]} :
                               {1'b0, instruction[6:0]};
    wire target_valid = branch_target < program_length;
    wire branch_pin = opcode == 4'h3 && pin < 3'd2 &&
                      instruction[15:7] == 9'd0 && target_valid;
    wire pin_edge = pin_sync[pin[0]] == level && pin_previous[pin[0]] != level;
    wire other_pin = pin_sync[!pin[0]];
    wire wait_edge = opcode == 4'h4 && pin < 3'd2 && instruction[15:2] == 14'd0;
    wire shift_in = opcode == 4'h5 && pin < 3'd2 && instruction[15:3] == 13'd0;
    wire branch_byte = opcode == 4'h6 && target_valid;
    wire byte_match = (shift_byte & instruction[19:12]) == instruction[11:4];
    wire branch_eq = opcode == 4'h7 && target_valid &&
                     (short_eq ? instruction[18:14] == 5'd0 : instruction[18:15] == 4'd0);
    wire [7:0] eq_byte = short_eq ? instruction[13:6] : instruction[14:7];
    wire load_byte = opcode == 4'h8 && instruction[19:8] == 12'd0;
    wire load_pair = opcode == 4'h8 && instruction[19:18] == 2'b10;
    wire [2:0] pair_base = {instruction[17:16], 1'b0};
    wire shift_out = opcode == 4'h9 && pin == 3'd1 && instruction[15:3] == 13'd0;
    wire jump = opcode == 4'hA && instruction[19:7] == 13'd0 && target_valid;
    wire call = opcode == 4'hA && instruction[19:7] == 13'h1000 && target_valid && !return_valid;
    wire ret = instruction == 24'hA40000 && return_valid && return_pc < program_length;
    wire start_timer = opcode == 4'hB && instruction[19:16] == 4'd0;
    wire branch_timer = opcode == 4'hB && instruction[19:7] == 13'h1000 && target_valid;
    wire branch_elapsed = opcode == 4'hB && instruction[19:7] == 13'h0800 && target_valid;
    wire scratch_access = opcode == 4'hC && instruction[19:4] == 16'd0;
    wire branch_scratch = opcode == 4'hC && instruction[19:10] == 10'h200 && target_valid;
    wire branch_pins = opcode == 4'hD && instruction[19:9] == 11'd0 && target_valid;
    wire branch_bit = opcode == 4'hE && instruction[19:11] == 9'd0 && target_valid;
    wire compare_elapsed = opcode == 4'hF;
    wire [19:0] elapsed_ticks = elapsed_clocks[27:8];
    wire branch_taken = (branch_pin && pin_sync[pin[0]] == level) ||
                        (branch_byte && byte_match) ||
                        (branch_eq && shift_byte == eq_byte) ||
                        (branch_timer && elapsed_ticks >= {4'b0, timer_deadline}) ||
                        (branch_elapsed && elapsed_match) ||
                        (branch_scratch && shift_byte == scratch[instruction[9:7]]) ||
                        (branch_pins && pin_sync == instruction[8:7]) ||
                        (branch_bit && shift_byte[instruction[10:8]] == instruction[7]);

    always @(posedge clk) begin
        if (!rst_n || run) begin
            elapsed_clocks <= 28'd0;
            timer_deadline <= 16'd0;
        end else if (running && clocks_left == 16'd0 && pc < program_length && start_timer) begin
            elapsed_clocks <= 28'd0;
            timer_deadline <= duration;
        end else if (running && !(&elapsed_clocks)) begin
            elapsed_clocks <= elapsed_clocks + 28'd1;
        end
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            pin_meta <= 2'b0;
            pin_sync <= 2'b0;
            pin_previous <= 2'b0;
        end else begin
            pin_meta <= pin_in;
            pin_sync <= pin_meta;
            pin_previous <= pin_sync;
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
            pc          <= 8'd0;
            clocks_left <= 16'd0;
            shift_byte  <= 8'd0;
            bit_index   <= 3'd0;
            return_pc   <= 8'd0;
            return_valid <= 1'b0;
            elapsed_match <= 1'b0;
            for (scratch_index = 0; scratch_index < 8; scratch_index = scratch_index + 1)
                scratch[scratch_index] <= 8'd0;
        end else if (run) begin
            running     <= 1'b1;
            pc          <= 8'd0;
            clocks_left <= 16'd0;
            shift_byte  <= 8'd0;
            bit_index   <= 3'd0;
            return_valid <= 1'b0;
            elapsed_match <= 1'b0;
        end else if (running) begin
            if (clocks_left != 16'd0) begin
                clocks_left <= clocks_left - 16'd1;
            end else if (pc >= program_length) begin
                running <= 1'b0;
            end else if (branch_pin || branch_byte || branch_eq || branch_timer ||
                         branch_pins || branch_bit || branch_elapsed || branch_scratch) begin
                pc <= branch_taken ? branch_target : pc + 8'd1;
            end else if (jump || call) begin
                if (call) begin
                    return_pc <= pc + 8'd1;
                    return_valid <= 1'b1;
                end
                pc <= branch_target;
            end else if (ret) begin
                pc <= return_pc;
                return_valid <= 1'b0;
            end else if (scratch_access) begin
                if (instruction[3])
                    scratch[instruction[2:0]] <= shift_byte;
                else
                    shift_byte <= scratch[instruction[2:0]];
                pc <= pc + 8'd1;
            end else if (start_timer) begin
                elapsed_match <= 1'b0;
                pc <= pc + 8'd1;
            end else if (compare_elapsed) begin
                elapsed_match <= elapsed_ticks >= instruction[19:0];
                pc <= pc + 8'd1;
            end else if (wait_edge) begin
                if (pin_edge && (!instruction[1] || other_pin == instruction[0]))
                    pc <= pc + 8'd1;
            end else if (load_byte) begin
                shift_byte <= instruction[7:0];
                pc         <= pc + 8'd1;
            end else if (load_pair) begin
                scratch[pair_base]        <= instruction[15:8];
                scratch[pair_base + 3'd1] <= instruction[7:0];
                pc                       <= pc + 8'd1;
            end else if (shift_in || shift_out) begin
                if (pin_edge) begin
                    shift_byte <= {shift_byte[6:0], shift_in && other_pin};
                    if (shift_out) begin
                        tx_out <= 1'b0;
                        tx_oe  <= !shift_byte[7];
                    end
                    if (bit_index == instruction[2:0]) begin
                        bit_index <= 3'd0;
                        pc        <= pc + 8'd1;
                    end else begin
                        bit_index <= bit_index + 3'd1;
                    end
                end
            end else if ((drive || open_drain) && duration != 16'd0) begin
                tx_out      <= drive && level;
                tx_oe       <= drive || level;
                // The execution edge starts the first clock of the hold.
                clocks_left <= duration - 16'd1;
                pc          <= pc + 8'd1;
            end else begin
                // HALT (word zero) and invalid instructions stop execution.
                running <= 1'b0;
            end
        end
    end
endmodule
