module vicarius_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        write_en,
    input  wire [7:0]  write_addr,
    input  wire [31:0] write_data,
    input  wire        preload_en,
    input  wire [5:0]  preload_addr,
    input  wire [7:0]  preload_data,
    input  wire [8:0]  program_length,
    input  wire        extended,
    input  wire        run,
    input  wire [7:0]  pin_in,
    input  wire        feedback_enable,
    input  wire [1:0]  feedback_status,
    output wire [7:0]  pin_out,
    output wire [7:0]  pin_oe,
    output reg  [7:0]  event_tags
);
    reg [7:0] software_pin_out, software_pin_oe;
    reg [7:0] data_memory [0:63];
    reg [63:0] data_valid;
    reg [6:0] data_length;
    reg [6:0] data_ptr;
    reg        running;
    reg [8:0]  pc;
    reg [15:0] clocks_left;
    (* async_reg = "true" *) reg [7:0] pin_meta, pin_sync_physical;
    wire [7:0] pin_sync = {feedback_enable ? feedback_status : pin_sync_physical[7:6],
                           pin_sync_physical[5:0]};
    reg [7:0] pin_previous;
    reg [7:0] shift_byte;
    reg [2:0] bit_index;
    reg [7:0] scratch [0:7];
    integer scratch_index;
    integer pin_index;
    reg [8:0] return_pc;
    reg       return_valid;
    reg [27:0] elapsed_clocks;
    reg [15:0] timer_deadline;
    reg        elapsed_match;

    wire [31:0] fetched_word;
    wire [23:0] instruction = fetched_word[23:0];
    wire [15:0] duration = instruction[15:0];
    wire [3:0] opcode = instruction[23:20];
    wire [2:0] pin = instruction[19:17];
    wire level = instruction[16];
    wire drive = opcode == 4'h1;
    wire open_drain = opcode == 4'h2;
    wire short_eq = opcode == 4'h7 && !instruction[19];
    reg target_high;
    always @* begin
        case (opcode)
            4'h7: target_high = instruction[15];
            4'hC: target_high = instruction[10];
            4'hD: target_high = instruction[9];
            4'hE: target_high = instruction[11];
            default: target_high = instruction[7];
        endcase
    end
    wire [8:0] branch_target = opcode == 4'h6 ? {5'b0, instruction[3:0]} :
                               short_eq ? {3'b0, instruction[5:0]} :
                               {1'b0, extended && target_high, instruction[6:0]};
    wire target_valid = branch_target < program_length;
    wire branch_pin = opcode == 4'h3 && instruction[15:8] == 8'd0 && (extended || !instruction[7]) && target_valid;
    wire selected_input = pin_sync[pin];
    wire pin_edge = selected_input == level && pin_previous[pin] != level;
    wire other_pin = pin_sync[!pin[0]];
    wire wait_edge = opcode == 4'h4 && instruction[15:2] == 14'd0 &&
                     (!instruction[1] || pin < 3'd2);
    wire legacy_shift = instruction[15:3] == 13'd0;
    wire explicit_shift = instruction[15:14] == 2'b01 &&
                          instruction[9:3] == 7'd0 && pin != instruction[12:10];
    wire shift_in = opcode == 4'h5 && (explicit_shift || (legacy_shift && pin < 3'd2));
    wire shift_out = opcode == 4'h9 && (explicit_shift || (legacy_shift && pin == 3'd1));
    wire [2:0] shift_data_pin = instruction[14] ? instruction[12:10] : {2'b00, !pin[0]};
    wire shift_lsb_first = instruction[13];
    wire shift_input_bit = shift_in && pin_sync[shift_data_pin];
    wire shift_output_bit = shift_lsb_first ? shift_byte[0] : shift_byte[7];
    wire sample_in = opcode == 4'h5 && !level && instruction[15:0] == 16'h8000;
    wire branch_byte = opcode == 4'h6 && target_valid;
    wire byte_match = (shift_byte & instruction[19:12]) == instruction[11:4];
    wire branch_eq = opcode == 4'h7 && target_valid &&
                     (short_eq ? instruction[18:14] == 5'd0 : (instruction[18:16] == 3'd0 && (extended || !instruction[15])));
    wire [7:0] eq_byte = short_eq ? instruction[13:6] : instruction[14:7];
    wire load_byte = opcode == 4'h8 && instruction[19:8] == 12'd0;
    wire load_pair = opcode == 4'h8 && instruction[19:18] == 2'b10;
    wire [2:0] pair_base = {instruction[17:16], 1'b0};
    wire data_seek = instruction[23:16] == 8'h8C && instruction[15:6] == 10'd0 && (extended || !instruction[5]);
    wire data_transfer = instruction[23:16] == 8'h8D && instruction[15:1] == 15'd0;
    wire indexed_transfer = extended && instruction[23:16] == 8'h8D &&
                            instruction[15:12] == 4'd0 && instruction[4];
    wire [2:0] scratch_register = instruction[2:0];
    wire [7:0] scratch_byte = scratch[scratch_register];
    wire [8:0] indexed_address = {1'b0, scratch_byte} + {3'b0, instruction[11:6]};
    wire [5:0] data_address = indexed_transfer ? indexed_address[5:0] : data_ptr[5:0];
    wire branch_data_end = instruction[23:16] == 8'h8E && instruction[15:8] == 8'd0 && (extended || !instruction[7]) &&
                           target_valid;
    wire data_in_bounds = indexed_transfer ? indexed_address < 9'd64 :
                          !data_ptr[6] && (extended || !data_ptr[5]);
    wire data_direction_write = indexed_transfer ? instruction[3] : instruction[0];
    wire data_write = running && clocks_left == 16'd0 && pc < program_length &&
                      (data_transfer || indexed_transfer) && data_direction_write && data_in_bounds;
    wire burst_store;
    wire [5:0] burst_read_addr, burst_write_addr;
    wire [7:0] burst_data;
    wire buffer_write_en = rst_n && (preload_en || data_write || burst_store);
    wire [5:0] buffer_write_addr = preload_en ? preload_addr :
                                   burst_store ? burst_write_addr : data_address;
    wire [7:0] buffer_write_byte = preload_en ? preload_data : burst_store ? burst_data : shift_byte;
    wire [7:0] buffer_read_byte = data_valid[burst_read_addr] ? data_memory[burst_read_addr] : 8'd0;
    wire jump = opcode == 4'hA && instruction[19:8] == 12'd0 && (extended || !instruction[7]) && target_valid;
    wire call = opcode == 4'hA && instruction[19:8] == 12'h800 && (extended || !instruction[7]) && target_valid && !return_valid;
    wire ret = instruction == 24'hA40000 && return_valid && return_pc < program_length;
    wire start_timer = opcode == 4'hB && instruction[19:16] == 4'd0;
    wire wait_clocks = opcode == 4'hB && instruction[19:16] == 4'd1;
    wire branch_timer = opcode == 4'hB && instruction[19:8] == 12'h800 && (extended || !instruction[7]) && target_valid;
    wire branch_elapsed = opcode == 4'hB && instruction[19:8] == 12'h400 && (extended || !instruction[7]) && target_valid;
    wire scratch_access = opcode == 4'hC && instruction[19:4] == 16'd0;
    wire branch_scratch = opcode == 4'hC && instruction[19:11] == 9'h100 && (extended || !instruction[10]) && target_valid;
    wire branch_pins = opcode == 4'hD && instruction[19:10] == 10'd0 && (extended || !instruction[9]) && target_valid;
    wire set_pins = opcode == 4'hD && instruction[19:16] == 4'h8;
    wire branch_bit = opcode == 4'hE && instruction[19:12] == 8'd0 && (extended || !instruction[11]) && target_valid;
    wire compare_elapsed = opcode == 4'hF;
    wire [19:0] elapsed_ticks = elapsed_clocks[27:8];
    wire branch_taken = (branch_pin && selected_input == level) ||
                        (branch_byte && byte_match) ||
                        (branch_eq && shift_byte == eq_byte) ||
                        (branch_timer && elapsed_ticks >= {4'b0, timer_deadline}) ||
                        (branch_elapsed && elapsed_match) ||
                        (branch_scratch && shift_byte == scratch[instruction[9:7]]) ||
                        (branch_pins && pin_sync[1:0] == instruction[8:7]) ||
                        (branch_bit && shift_byte[instruction[10:8]] == instruction[7]) ||
                        (branch_data_end && data_ptr >= data_length);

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
            pin_meta <= 8'd0;
            pin_sync_physical <= 8'd0;
            pin_previous <= 8'd0;
        end else begin
            pin_meta <= pin_in;
            pin_sync_physical <= pin_meta;
            pin_previous <= pin_sync;
        end
    end

    wire conditional_branch = branch_pin || branch_byte || branch_eq || branch_timer ||
                              branch_pins || branch_bit || branch_elapsed || branch_scratch ||
                              branch_data_end;
    wire timed_instruction = (drive || open_drain || wait_clocks) && duration != 16'd0;
    wire edge_ready = pin_edge && (!instruction[1] || other_pin == instruction[0]);
    wire shift_done = pin_edge && bit_index == instruction[2:0];
    wire shift = shift_in || shift_out;
    wire burst_set_period = extended && instruction[23:12] == 12'h8F0;
    wire burst_set_pins = extended && instruction[23:12] == 12'h8F1;
    wire usb_frame = instruction[23:12] >= 12'h8F5 && instruction[23:12] <= 12'h8F7;
    wire burst_crc5 = instruction[23:12] == 12'h8F3 || instruction[23:12] == 12'h8F6;
    wire burst_crc16 = instruction[23:12] == 12'h8F4 || instruction[23:12] == 12'h8F7;
    wire burst_crc = burst_crc5 || burst_crc16;
    wire burst_request = extended && (instruction[23:12] == 12'h8F2 || burst_crc || usb_frame);
    wire timed_tx = instruction[6];
    wire external_clock = instruction[7];
    wire timed_rx = instruction[8];
    wire nrzi = instruction[9];
    wire usb_stuff = instruction[10];
    wire rx_recover = instruction[11];
    reg [11:0] burst_period, burst_pins;
    reg burst_pins_set;
    wire [2:0] burst_clock_pin = burst_pins[11:9];
    wire [2:0] burst_tx_pin = burst_pins[8:6];
    wire [2:0] burst_rx_pin = burst_pins[5:3];
    wire burst_active, burst_done, burst_stuff_error, burst_crc_error, burst_frame_error;
    wire burst_start_check = running && clocks_left == 16'd0 && pc < program_length &&
                             burst_request && !burst_active;
    wire burst_valid = burst_pins_set &&
                       {1'b0, data_ptr} + {2'b0, instruction[5:0]} < 8'd64 &&
                       (!burst_crc || (usb_stuff && burst_pins[0] &&
                           (burst_crc5 ? instruction[5:0] == 6'd3 : instruction[5:0] != 6'd0))) &&
                       (!usb_stuff || nrzi) &&
                       (!rx_recover || (timed_rx && nrzi && burst_period >= 12'd8)) &&
                       (!usb_frame || (usb_stuff && burst_pins[0] && instruction[5:0] != 6'd0 &&
                           (!timed_rx || (rx_recover && burst_clock_pin != burst_rx_pin)))) &&
                       (!nrzi || timed_rx || (timed_tx && burst_clock_pin != burst_tx_pin)) &&
                       (timed_tx || timed_rx ?
                         !external_clock && timed_tx != timed_rx && burst_period >= 12'd2 :
                         ((external_clock || burst_period >= 12'd4) && burst_tx_pin != burst_rx_pin &&
                          burst_clock_pin != burst_tx_pin && burst_clock_pin != burst_rx_pin));
    wire burst_fault = burst_start_check && !burst_valid;
    wire [7:0] burst_pin_mask, burst_pin_levels, burst_pin_enables;
    wire [7:0] owned_pins = burst_active ? burst_pin_mask : 8'd0;
    assign pin_out = (software_pin_out & ~owned_pins) | (burst_pin_levels & owned_pins);
    assign pin_oe = (software_pin_oe & ~owned_pins) | (burst_pin_enables & owned_pins);

    vicarius_burst burst (
        .clk(clk), .clear(!rst_n || run), .start(burst_start_check && burst_valid),
        .timed_tx(timed_tx), .timed_rx(timed_rx),
        .external_clock(external_clock), .nrzi(nrzi), .usb_stuff(usb_stuff), .period(burst_period),
        .rx_recover(rx_recover), .usb_frame(usb_frame),
        .crc_enabled(burst_crc), .crc5(burst_crc5),
        .clock_pin(burst_clock_pin), .tx_pin(burst_tx_pin), .rx_pin(burst_rx_pin),
        .idle_high(burst_pins[2]), .sample_trailing(burst_pins[1]), .lsb_first(burst_pins[0]),
        .first_addr(data_address), .length_minus_one(instruction[5:0]),
        .pad_in(pin_sync), .previous_pad_in(pin_previous),
        .data_in(buffer_read_byte), .active(burst_active),
        .done(burst_done), .stuff_error(burst_stuff_error), .crc_error(burst_crc_error),
        .frame_error(burst_frame_error),
        .read_addr(burst_read_addr), .store_byte(burst_store),
        .write_addr(burst_write_addr), .data_out(burst_data), .pin_mask(burst_pin_mask),
        .pin_levels(burst_pin_levels), .pin_enables(burst_pin_enables)
    );

    wire advance = conditional_branch || scratch_access || start_timer || compare_elapsed ||
                   load_byte || load_pair || data_seek || data_transfer || indexed_transfer || sample_in ||
                   set_pins || timed_instruction || (wait_edge && edge_ready) || (shift && shift_done) ||
                   burst_set_period || burst_set_pins || burst_done || burst_fault;
    reg [8:0] next_pc;
    always @* begin
        next_pc = pc;
        if (!rst_n || run)
            next_pc = 9'd0;
        else if (running && clocks_left == 16'd0 && pc < program_length) begin
            if ((conditional_branch && branch_taken) || jump || call)
                next_pc = branch_target;
            else if (ret)
                next_pc = return_pc;
            else if (advance)
                next_pc = pc + 9'd1;
        end
    end

    // A synchronous SRAM reads the next execution address on the same edge
    // that updates the PC. Stalls reread the current word.
`ifdef VICARIUS_INSTRUCTION_SRAM
    wire fetch = run || (running && next_pc < program_length);
    wire [31:0] sram_word;
    RM_IHPSG13_1P_256x32_c2_bm_bist imem (
        .A_CLK(clk), .A_MEN(rst_n && (write_en || fetch)),
        .A_WEN(write_en), .A_REN(!write_en),
        .A_ADDR(write_en ? write_addr : next_pc[7:0]),
        .A_DIN(write_data), .A_DLY(1'b1), .A_DOUT(sram_word), .A_BM(32'hffffffff),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
        .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0),
        .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
    );
    assign fetched_word = sram_word;
`else
    reg [31:0] program_memory [0:255];
    assign fetched_word = program_memory[pc[7:0]];
    always @(posedge clk) begin
        if (write_en)
            program_memory[write_addr] <= write_data;
    end
`endif

    always @(posedge clk)
        pc <= next_pc;

    // Commit is independent of a PC change: a self-jump is a valid event.
    // A rejected burst advances for error handling but emits no marker.
    always @(posedge clk) begin
        if (!rst_n || run)
            event_tags <= 8'd0;
        else if (running && clocks_left == 16'd0 && pc < program_length &&
                 ((advance && !burst_fault) || jump || call || ret))
            event_tags <= fetched_word[31:24];
        else
            event_tags <= 8'd0;
    end

    // Clear the validity bits on reset so uninitialized memory reads as zero.
    always @(posedge clk) begin
        if (buffer_write_en)
            data_memory[buffer_write_addr] <= buffer_write_byte;
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            data_valid  <= 64'd0;
            data_length <= 7'd0;
        end else if (buffer_write_en) begin
            data_valid[buffer_write_addr] <= 1'b1;
            if ({1'b0, buffer_write_addr} >= data_length)
                data_length <= {1'b0, buffer_write_addr} + 7'd1;
        end
    end

    always @(posedge clk) begin
        if (!rst_n) begin
            software_pin_out <= 8'd0;
            software_pin_oe  <= 8'd0;
            running     <= 1'b0;
            clocks_left <= 16'd0;
            shift_byte  <= 8'd0;
            data_ptr    <= 7'd0;
            bit_index   <= 3'd0;
            return_pc   <= 9'd0;
            return_valid <= 1'b0;
            elapsed_match <= 1'b0;
            burst_period   <= 12'd0;
            burst_pins     <= 12'd0;
            burst_pins_set <= 1'b0;
            for (scratch_index = 0; scratch_index < 8; scratch_index = scratch_index + 1)
                scratch[scratch_index] <= 8'd0;
        end else if (run) begin
            running     <= 1'b1;
            clocks_left <= 16'd0;
            shift_byte  <= 8'd0;
            data_ptr    <= 7'd0;
            bit_index   <= 3'd0;
            return_valid <= 1'b0;
            elapsed_match <= 1'b0;
            burst_period   <= 12'd0;
            burst_pins_set <= 1'b0;
        end else if (running) begin
            if (clocks_left != 16'd0) begin
                clocks_left <= clocks_left - 16'd1;
            end else if (pc >= program_length) begin
                running <= 1'b0;
            end else if (conditional_branch || jump || call || ret || wait_edge) begin
                if (call) begin
                    return_pc <= pc + 9'd1;
                    return_valid <= 1'b1;
                end else if (ret)
                    return_valid <= 1'b0;
            end else if (scratch_access) begin
                if (instruction[3])
                    scratch[scratch_register] <= shift_byte;
                else
                    shift_byte <= scratch_byte;
            end else if (start_timer) begin
                elapsed_match <= 1'b0;
            end else if (compare_elapsed) begin
                elapsed_match <= elapsed_ticks >= instruction[19:0];
            end else if (load_byte) begin
                shift_byte <= instruction[7:0];
            end else if (load_pair) begin
                scratch[pair_base]        <= instruction[15:8];
                scratch[pair_base + 3'd1] <= instruction[7:0];
            end else if (data_seek) begin
                data_ptr <= {1'b0, instruction[5:0]};
            end else if (data_transfer || indexed_transfer) begin
                if (!data_direction_write)
                    shift_byte <= data_in_bounds ? buffer_read_byte : 8'd0;
                if (data_in_bounds) begin
                    if (data_transfer)
                        data_ptr <= data_ptr + 7'd1;
                    else if (instruction[5])
                        scratch[scratch_register] <= scratch_byte + 8'd1;
                end
            end else if (burst_set_period) begin
                burst_period <= instruction[11:0];
            end else if (burst_set_pins) begin
                burst_pins     <= instruction[11:0];
                burst_pins_set <= 1'b1;
            end else if (burst_request) begin
                if (burst_done || burst_fault)
                    shift_byte <= {4'd0, burst_done && burst_frame_error,
                                   burst_done && !burst_frame_error && !burst_stuff_error && burst_crc_error,
                                   burst_done && !burst_frame_error && burst_stuff_error, burst_fault};
            end else if (sample_in) begin
                shift_byte <= {shift_byte[6:0], selected_input};
            end else if (shift_in || shift_out) begin
                if (pin_edge) begin
                    shift_byte <= shift_lsb_first ? {shift_input_bit, shift_byte[7:1]} :
                                                    {shift_byte[6:0], shift_input_bit};
                    if (shift_out) begin
                        software_pin_out[shift_data_pin] <= 1'b0;
                        software_pin_oe[shift_data_pin]  <= !shift_output_bit;
                    end
                    if (bit_index == instruction[2:0]) begin
                        bit_index <= 3'd0;
                    end else begin
                        bit_index <= bit_index + 3'd1;
                    end
                end
            end else if (set_pins) begin
                // Per pin: 00 keeps state, 01 releases, 10 drives low, 11 drives high.
                for (pin_index = 0; pin_index < 8; pin_index = pin_index + 1) begin
                    if (instruction[2 * pin_index +: 2] != 2'b00) begin
                        software_pin_oe[pin_index] <= instruction[2 * pin_index + 1];
                        software_pin_out[pin_index] <= &instruction[2 * pin_index +: 2];
                    end
                end
            end else if (timed_instruction) begin
                if (!wait_clocks) begin
                    software_pin_out[pin] <= drive && level;
                    software_pin_oe[pin]  <= drive || level;
                end
                // The execution edge starts the first clock of the hold.
                clocks_left <= duration - 16'd1;
            end else begin
                // HALT (word zero) and invalid instructions stop execution.
                running <= 1'b0;
            end
        end
    end
endmodule
