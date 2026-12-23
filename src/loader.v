module vicarius_loader #(
    parameter EVENT_PRESENT = 1'b1,
    parameter WAVE_PRESENT = 1'b1
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [3:0]  data,
    input  wire        req,
    output reg         ack,
    output wire        write_en,
    output reg  [7:0]  write_addr,
    output wire [31:0] write_data,
    output wire        preload_en,
    output reg  [5:0]  preload_addr,
    output wire [7:0]  preload_data,
    output reg  [8:0]  program_length,
    output reg  [8:0]  program_length_b,
    output reg  [1:0]  pin_mode,
    output reg         bank_b,
    output reg  [159:0] rule_config,
    output reg  [3:0] feedback_select,
    output reg         event_enable,
    output reg         waveform_enable,
    output reg  [59:0] waveform_config,
    output reg         trace_bank,
    output wire        trace_cmd_valid,
    output wire [3:0]  trace_cmd,
    input  wire        trace_cmd_ready,
    output reg         extended,
    output reg         run
);
    localparam [3:0] LENGTH_LOW       = 4'd0,
                     LENGTH_HIGH      = 4'd1,
                     LOAD_WORDS       = 4'd2,
                     WAIT_RUN         = 4'd3,
                     LOCKED           = 4'd4,
                     DATA_LENGTH_LOW  = 4'd5,
                     DATA_LENGTH_HIGH = 4'd6,
                     LOAD_DATA        = 4'd7,
                     VERSION          = 4'd8,
                     DUAL_MODE        = 4'd9,
                     FEEDBACK_SELECT  = 4'd10,
                     RULE_CONFIG      = 4'd11,
                     RULE_CHECK       = 4'd12,
                     TRACE_CONFIG     = 4'd13,
                     WAVE_CONFIG      = 4'd14,
                     WAVE_CHECK       = 4'd15;

    reg [3:0] state;
    reg req_meta, req_sync;
    reg [3:0] sampled_data;
    reg [3:0] length_low;
    reg [2:0] nibble_index;
    reg [27:0] word_shift;
    reg marked_words;
    reg has_rules;
    reg has_trace, dual_trace, wave_format, launched;
    reg [5:0] config_nibble;
    reg [6:0] data_length;

    // The host holds the nibble until acknowledgment. The request synchronizer
    // gives the registered data a full cycle to settle before it is consumed.
    wire received = req_sync != ack;
    wire bank_command = dual_trace && (sampled_data == 4'h8 || sampled_data == 4'h9);
    assign trace_cmd_valid = rst_n && received && state == LOCKED && has_trace && launched && !bank_command;
    assign trace_cmd = sampled_data;
    wire [7:0] requested_length = {sampled_data, length_low};
    wire [8:0] current_length = bank_b ? program_length_b : program_length;
    wire rule_a_enabled = (|rule_config[15:0]) && (|rule_config[31:16]);
    wire rule_b_enabled = (|rule_config[95:80]) && (|rule_config[111:96]);
    wire rule_a_valid = rule_config[79:0] == 80'd0 ||
                        (rule_a_enabled && rule_config[55:32] <= rule_config[79:56]);
    wire rule_b_valid = rule_config[159:80] == 80'd0 ||
                        (rule_b_enabled && rule_config[135:112] <= rule_config[159:136]);
    wire last_word_nibble = nibble_index == (marked_words ? 3'd7 : 3'd5);
    assign write_data = marked_words ? {sampled_data, word_shift} :
                        {8'd0, sampled_data, word_shift[27:8]};
    assign write_en = rst_n && received && state == LOAD_WORDS && last_word_nibble;
    assign preload_data = requested_length;
    assign preload_en = rst_n && received && state == LOAD_DATA && nibble_index[0];

    always @(posedge clk) begin
        if (!rst_n) begin
            req_meta       <= 1'b0;
            req_sync       <= 1'b0;
            sampled_data   <= 4'd0;
            ack            <= 1'b0;
            run            <= 1'b0;
            state          <= LENGTH_LOW;
            length_low     <= 4'd0;
            nibble_index   <= 3'd0;
            word_shift     <= 28'd0;
            marked_words   <= 1'b0;
            write_addr     <= 8'd0;
            preload_addr   <= 6'd0;
            data_length    <= 7'd0;
            extended       <= 1'b0;
            program_length <= 9'd0;
            program_length_b <= 9'd0;
            pin_mode       <= 2'd0;
            bank_b         <= 1'b0;
            has_rules      <= 1'b0;
            has_trace      <= 1'b0;
            dual_trace     <= 1'b0;
            wave_format    <= 1'b0;
            trace_bank     <= 1'b0;
            launched       <= 1'b0;
            event_enable   <= 1'b0;
            waveform_enable <= 1'b0;
            waveform_config <= 60'd0;
            config_nibble  <= 6'd0;
            rule_config    <= 160'd0;
            feedback_select <= 4'd0;
        end else begin
            req_meta <= req;
            req_sync <= req_meta;
            sampled_data <= data;
            run      <= 1'b0;

            if (state == WAVE_CHECK) begin
                if (waveform_config[11:10] == 0 && !waveform_config[39] &&
                    waveform_config[38:36] != 3'd4 && waveform_config[59:57] == 0)
                    state <= DUAL_MODE;
                else
                    state <= LOCKED;
            end
            if (state == RULE_CHECK) begin
                if (rule_a_valid && rule_b_valid &&
                    (feedback_select[1:0] != 1 || rule_a_enabled) &&
                    (feedback_select[1:0] != 2 || rule_b_enabled) &&
                    (feedback_select[3:2] != 1 || rule_a_enabled) &&
                    (feedback_select[3:2] != 2 || rule_b_enabled))
                    state <= LENGTH_LOW;
                else
                    state <= LOCKED;
            end
            if (received && (!trace_cmd_valid || trace_cmd_ready)) begin
                ack <= req_sync;
                case (state)
                    LENGTH_LOW: begin
                        length_low <= sampled_data;
                        state      <= LENGTH_HIGH;
                    end
                    LENGTH_HIGH: begin
                        if (extended) begin
                            if (bank_b)
                                program_length_b <= {1'b0, requested_length} + 9'd1;
                            else
                                program_length <= {1'b0, requested_length} + 9'd1;
                            state <= DATA_LENGTH_LOW;
                        end else if (requested_length == 0) begin
                            state <= VERSION;
                        end else if (requested_length <= 8'd128) begin
                            program_length <= {1'b0, requested_length};
                            state          <= LOAD_WORDS;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    VERSION: begin
                        if (sampled_data == 4'd1 || sampled_data == 4'd2) begin
                            extended <= 1'b1;
                            marked_words <= sampled_data == 4'd2;
                            state <= LENGTH_LOW;
                        end else if (sampled_data == 4'd3 || sampled_data == 4'd4 ||
                                     (sampled_data == 4'd5 && EVENT_PRESENT) ||
                                     (sampled_data == 4'd6 && WAVE_PRESENT) ||
                                     (sampled_data == 4'd7 && EVENT_PRESENT && WAVE_PRESENT)) begin
                            extended <= 1'b1;
                            marked_words <= 1'b1;
                            has_rules <= sampled_data != 4'd3;
                            has_trace <= sampled_data >= 4'd5;
                            dual_trace <= sampled_data == 4'd7;
                            wave_format <= sampled_data >= 4'd6;
                            trace_bank <= sampled_data == 4'd6;
                            state <= sampled_data >= 4'd5 ? TRACE_CONFIG : DUAL_MODE;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    TRACE_CONFIG: begin
                        if (sampled_data <= (dual_trace ? 4'd3 : 4'd1)) begin
                            event_enable <= dual_trace ? sampled_data[0] : (!wave_format && sampled_data[0]);
                            waveform_enable <= dual_trace ? sampled_data[1] : (wave_format && sampled_data[0]);
                            config_nibble <= 0;
                            state <= wave_format ? WAVE_CONFIG : DUAL_MODE;
                        end else
                            state <= LOCKED;
                    end
                    WAVE_CONFIG: begin
                        waveform_config <= {sampled_data, waveform_config[59:4]};
                        if (config_nibble == 6'd14)
                            state <= WAVE_CHECK;
                        else
                            config_nibble <= config_nibble + 6'd1;
                    end
                    DUAL_MODE: begin
                        if (sampled_data == 4'd1 || sampled_data == 4'd2 ||
                            (has_trace && sampled_data == 4'd0)) begin
                            pin_mode <= sampled_data[1:0];
                            state <= has_rules ? FEEDBACK_SELECT : LENGTH_LOW;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    FEEDBACK_SELECT: begin
                        if (sampled_data[1:0] != 2'd3 && sampled_data[3:2] != 2'd3 &&
                            (pin_mode != 0 || sampled_data == 0)) begin
                            feedback_select <= sampled_data;
                            config_nibble <= 6'd0;
                            state <= RULE_CONFIG;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    RULE_CONFIG: begin
                        rule_config <= {sampled_data, rule_config[159:4]};
                        if (config_nibble == 6'd39)
                            state <= RULE_CHECK;
                        else
                            config_nibble <= config_nibble + 6'd1;
                    end
                    LOAD_WORDS: begin
                        if (last_word_nibble) begin
                            nibble_index <= 3'd0;
                            if ({1'b0, write_addr} == current_length - 9'd1)
                                state <= extended && data_length != 0 ? LOAD_DATA : WAIT_RUN;
                            else
                                write_addr <= write_addr + 8'd1;
                        end else begin
                            word_shift   <= {sampled_data, word_shift[27:4]};
                            nibble_index <= nibble_index + 3'd1;
                        end
                    end
                    WAIT_RUN: begin
                        if (sampled_data == 4'hA) begin
                            if (pin_mode != 2'd0 && !bank_b) begin
                                // Arm A, then parse B using a fresh set of upload cursors.
                                bank_b <= 1'b1;
                                write_addr <= 8'd0;
                                preload_addr <= 6'd0;
                                data_length <= 7'd0;
                                nibble_index <= 3'd0;
                                state <= LENGTH_LOW;
                            end else begin
                                // Both banks are complete. One launch edge for both engines.
                                run <= 1'b1;
                                launched <= 1'b1;
                                state <= LOCKED;
                            end
                        end else if (!extended && sampled_data == 4'hB && data_length == 0) begin
                            state <= DATA_LENGTH_LOW;
                        end else if (extended) begin
                            state <= LOCKED;
                        end
                    end
                    DATA_LENGTH_LOW: begin
                        length_low <= sampled_data;
                        state      <= DATA_LENGTH_HIGH;
                    end
                    DATA_LENGTH_HIGH: begin
                        if (extended && requested_length <= 8'd64) begin
                            data_length <= requested_length[6:0];
                            state <= LOAD_WORDS;
                        end else if (!extended && requested_length >= 8'd1 && requested_length <= 8'd32) begin
                            data_length <= {1'b0, requested_length[5:0]};
                            state       <= LOAD_DATA;
                        end else begin
                            state <= LOCKED;
                        end
                    end
                    LOAD_DATA: begin
                        if (nibble_index[0]) begin
                            nibble_index <= 3'd0;
                            if ({1'b0, preload_addr} == data_length - 7'd1)
                                state <= WAIT_RUN;
                            else
                                preload_addr <= preload_addr + 6'd1;
                        end else begin
                            length_low   <= sampled_data;
                            nibble_index <= 3'd1;
                        end
                    end
                    LOCKED: if (launched && bank_command)
                        trace_bank <= sampled_data[0];
                    default: state <= LOCKED;
                endcase
            end
        end
    end
endmodule
