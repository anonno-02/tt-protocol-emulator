// Triggered waveform history. All signals are observed in physical pin order.
module vicarius_waveform_recorder (
    input wire clk, rst_n, run, enable,
    input wire [31:0] cycle,
    input wire [59:0] config_bits,
    input wire [15:0] tags,
    input wire [7:0] pins_in, pins_out, pins_oe,
    input wire [3:0] rule_status,
    input wire cmd_valid,
    input wire [3:0] cmd,
    output wire cmd_ready,
    output reg read_mode,
    output reg [3:0] reply,
    output reg active
);
    wire [9:0] divider = config_bits[9:0];
    wire [7:0] pre = config_bits[19:12];
    wire [15:0] event_mask = config_bits[35:20];
    wire [2:0] rule_select = config_bits[38:36];
    wire [7:0] rise_mask = config_bits[47:40];
    wire [7:0] fall_mask = config_bits[55:48];
    wire manual_enable = config_bits[56];
    localparam [1:0] IDLE=0, FETCH=1, LATCH=2, RESPOND=3;
    reg [1:0] command_state;
    reg [9:0] countdown;
    reg [7:0] previous_inputs, write_ptr, oldest;
    reg [3:0] previous_rules, cause;
    reg [8:0] count;
    reg [7:0] post_left;
    reg triggered, trigger_sample, wrapped, truncated, range_exhausted;
    reg [31:0] trigger_cycle, first_cycle, end_cycle;

    wire [1:0] selected_rule = rule_select[2] ? rule_status[3:2] : rule_status[1:0];
    wire [1:0] previous_rule = rule_select[2] ? previous_rules[3:2] : previous_rules[1:0];
    wire manual = manual_enable && cmd_valid && command_state == IDLE && cmd == 4'hF;
    wire stop = cmd_valid && command_state == IDLE && cmd == 4'hB;
    wire [3:0] causes = {manual,
        |((pins_in & ~previous_inputs & rise_mask) | (~pins_in & previous_inputs & fall_mask)),
        (rule_select[1:0] != 0 && selected_rule == rule_select[1:0] && previous_rule != selected_rule),
        |(tags & event_mask)};
    wire first_trigger = active && !triggered && (|causes);
    wire due = countdown == 0;
    wire mark_sample = (triggered || first_trigger) && !trigger_sample;
    wire pre_write = !triggered && !first_trigger && pre != 0;
    wire write_en = rst_n && active && due && (pre_write || mark_sample || trigger_sample);
    wire natural_stop = write_en && ((mark_sample && pre == 255) ||
                                     (trigger_sample && post_left == 1));
    wire range_limit = &cycle;
    wire [31:0] word_in = {3'd0, mark_sample, rule_status, pins_oe, pins_out, pins_in};

    always @(posedge clk) begin
        if (!rst_n || run) begin
            active <= rst_n && run && enable;
            countdown <= 0;
            previous_inputs <= rst_n ? pins_in : 8'd0;
            previous_rules <= 0;
            write_ptr <= 0;
            oldest <= 0;
            count <= 0;
            post_left <= 0;
            trigger_cycle <= 0;
            first_cycle <= 0;
            end_cycle <= 0;
            cause <= 0;
            triggered <= 0;
            trigger_sample <= 0;
            wrapped <= 0;
            truncated <= 0;
            range_exhausted <= 0;
        end else if (active) begin
            previous_inputs <= pins_in;
            previous_rules <= rule_status;
            if (due)
                countdown <= divider;
            else
                countdown <= countdown - 10'd1;
            if (first_trigger) begin
                triggered <= 1;
                trigger_cycle <= cycle;
                cause <= causes;
            end
            if (write_en) begin
                write_ptr <= write_ptr + 8'd1;
                if (count == 0)
                    first_cycle <= cycle;
                if (pre_write && count == {1'b0, pre}) begin
                    oldest <= oldest + 8'd1;
                    first_cycle <= first_cycle + {22'd0, divider} + 32'd1;
                    wrapped <= 1;
                end else
                    count <= count + 9'd1;
                if (mark_sample) begin
                    trigger_sample <= 1;
                    post_left <= 8'd255 - pre;
                    if (count < {1'b0, pre})
                        truncated <= 1;
                end else if (trigger_sample)
                    post_left <= post_left - 8'd1;
            end
            if (stop || range_limit || natural_stop) begin
                active <= 0;
                end_cycle <= cycle;
                range_exhausted <= range_limit;
                if ((triggered || first_trigger) && !natural_stop)
                    truncated <= 1;
            end
        end
    end

    reg [8:0] record_index;
    reg [2:0] nibble_index, header_index;
    reg stream_open, records;
    reg [27:0] shift;
    wire [7:0] flags = {1'b0, count == 256, wrapped, truncated,
                        range_exhausted, trigger_sample, triggered, enable};
    wire [31:0] header = {7'd0, count, flags, 8'd2};
    reg [31:0] next_header;
    always @* begin
        case (header_index)
            0: next_header = end_cycle;
            1: next_header = trigger_cycle;
            2: next_header = first_cycle;
            default: next_header = {2'd0, cause, divider, pre, oldest};
        endcase
    end
    wire read_en = rst_n && !active && command_state == FETCH;
    wire [7:0] addr = write_en ? write_ptr : oldest + record_index[7:0];
    wire [31:0] word_out;
`ifdef VICARIUS_INSTRUCTION_SRAM
    RM_IHPSG13_1P_256x32_c2_bm_bist memory (
        .A_CLK(clk), .A_MEN(write_en || read_en), .A_WEN(write_en),
        .A_REN(read_en), .A_ADDR(addr), .A_DIN(word_in), .A_DLY(1'b1),
        .A_DOUT(word_out), .A_BM(32'hffffffff),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
        .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0),
        .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
    );
`else
    reg [31:0] memory [0:255];
    reg [31:0] read_word;
    always @(posedge clk) begin
        if (write_en)
            memory[addr] <= word_in;
        else if (read_en)
            read_word <= memory[addr];
    end
    assign word_out = read_word;
`endif
    assign cmd_ready = command_state == RESPOND;

    // Frozen-bank readout: header followed by chronological words, LSN first.
    always @(posedge clk) begin
        if (!rst_n || run) begin
            command_state <= IDLE;
            read_mode <= 0;
            reply <= 0;
            stream_open <= 0;
            records <= 0;
            shift <= 0;
            header_index <= 0;
            nibble_index <= 0;
            record_index <= 0;
        end else begin
            case (command_state)
                IDLE: if (cmd_valid) begin
                    command_state <= RESPOND;
                    case (cmd)
                        4'hC: begin
                            read_mode <= 1;
                            stream_open <= !active;
                            records <= 0;
                            header_index <= 0;
                            nibble_index <= 0;
                            record_index <= 0;
                            reply <= active ? 4'd0 : header[3:0];
                            shift <= active ? 28'd0 : header[31:4];
                        end
                        4'hD: if (read_mode && stream_open) begin
                            if (nibble_index != 7) begin
                                reply <= shift[3:0];
                                shift <= {4'd0, shift[27:4]};
                                nibble_index <= nibble_index + 3'd1;
                            end else if (!records && header_index < 4) begin
                                reply <= next_header[3:0];
                                shift <= next_header[31:4];
                                header_index <= header_index + 3'd1;
                                nibble_index <= 0;
                            end else if (record_index < count) begin
                                records <= 1;
                                command_state <= FETCH;
                            end else begin
                                stream_open <= 0;
                                reply <= 0;
                            end
                        end else
                            reply <= 0;
                        4'hE: begin
                            read_mode <= 0;
                            stream_open <= 0;
                            reply <= 0;
                        end
                        default: ; // B stops, F triggers when enabled.
                    endcase
                end
                FETCH: command_state <= LATCH;
                LATCH: begin
                    reply <= word_out[3:0];
                    shift <= word_out[31:4];
                    nibble_index <= 0;
                    record_index <= record_index + 9'd1;
                    command_state <= RESPOND;
                end
                RESPOND: command_state <= IDLE;
            endcase
        end
    end
endmodule
