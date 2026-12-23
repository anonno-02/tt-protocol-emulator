/*
 * Copyright (c) 2024 Your Name
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module tt_um_top_ggly_frvr (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

    wire ack, run, write_en, preload_en, extended;
    wire [7:0] write_addr;
    wire [5:0] preload_addr;
    wire [7:0] preload_data;
    wire [8:0] program_length, program_length_b;
    wire [1:0] pin_mode;
    wire bank_b;
    wire event_enable, trace_cmd_valid, trace_cmd_ready, trace_read_mode, trace_bank;
    wire event_ready, wave_ready, event_read_mode, wave_read_mode;
    wire [3:0] event_reply, wave_reply;
    wire [3:0] trace_cmd, trace_reply;
    wire event_active, waveform_active, waveform_enable;
    wire [59:0] waveform_config;
    wire [159:0] rule_config;
    wire [3:0] feedback_select;
    wire [1:0] rule_status_a, rule_status_b;
    wire rule_overlap_a, rule_overlap_b;
    wire [1:0] feedback_a = feedback_select[1:0] == 1 ? rule_status_a : rule_status_b;
    wire [1:0] feedback_b = feedback_select[3:2] == 1 ? rule_status_a : rule_status_b;
    wire [31:0] write_data;
    wire [7:0] event_tags, event_tags_b;
    wire split = pin_mode != 2'd0;
    wire balanced = pin_mode == 2'd2;
    wire [7:0] input_a = {split ? 2'b0 : uio_in[7:6],
                          balanced ? 2'b0 : uio_in[5:4], uio_in[3:0]};
    wire [7:0] input_b = {4'b0, balanced ? uio_in[5:4] : 2'b0, uio_in[7:6]};
    wire [7:0] out_a, oe_a, out_b, oe_b;

`ifdef VICARIUS_WAVEFORM_ONLY
    localparam EVENT_PRESENT = 1'b0, WAVE_PRESENT = 1'b1;
    `define VICARIUS_INCLUDE_WAVE
`elsif VICARIUS_EVENT_ONLY
    localparam EVENT_PRESENT = 1'b1, WAVE_PRESENT = 1'b0;
    `define VICARIUS_INCLUDE_EVENT
`elsif VICARIUS_NO_EVENT_RECORDER
    localparam EVENT_PRESENT = 1'b0, WAVE_PRESENT = 1'b0;
`else
    localparam EVENT_PRESENT = 1'b1, WAVE_PRESENT = 1'b1;
    `define VICARIUS_INCLUDE_EVENT
    `define VICARIUS_INCLUDE_WAVE
`endif

    assign trace_cmd_ready = trace_bank ? wave_ready : event_ready;
    assign trace_read_mode = trace_bank ? wave_read_mode : event_read_mode;
    assign trace_reply = trace_bank ? wave_reply : event_reply;

    vicarius_loader #(.EVENT_PRESENT(EVENT_PRESENT), .WAVE_PRESENT(WAVE_PRESENT)) loader (
        .clk(clk),
        .rst_n(rst_n),
        .data(ui_in[3:0]),
        .req(ui_in[4]),
        .ack(ack),
        .write_en(write_en),
        .write_addr(write_addr),
        .write_data(write_data),
        .preload_en(preload_en),
        .preload_addr(preload_addr),
        .preload_data(preload_data),
        .program_length(program_length),
        .program_length_b(program_length_b),
        .pin_mode(pin_mode),
        .bank_b(bank_b),
        .rule_config(rule_config),
        .feedback_select(feedback_select),
        .event_enable(event_enable),
        .waveform_enable(waveform_enable), .waveform_config(waveform_config),
        .trace_bank(trace_bank), .trace_cmd_valid(trace_cmd_valid), .trace_cmd(trace_cmd),
        .trace_cmd_ready(trace_cmd_ready),
        .extended(extended),
        .run(run)
    );

    vicarius_engine engine (
        .clk(clk),
        .rst_n(rst_n),
        .write_en(write_en && !bank_b),
        .write_addr(write_addr),
        .write_data(write_data),
        .preload_en(preload_en && !bank_b),
        .preload_addr(preload_addr),
        .preload_data(preload_data),
        .program_length(program_length),
        .extended(extended),
        .run(run),
        .pin_in(input_a),
        .feedback_enable(split && feedback_select[1:0] != 0),
        .feedback_status(feedback_a),
        .pin_out(out_a),
        .pin_oe(oe_a),
        .event_tags(event_tags)
    );

    vicarius_engine engine_b (
        .clk(clk),
        .rst_n(rst_n && split),
        .write_en(write_en && bank_b),
        .write_addr(write_addr),
        .write_data(write_data),
        .preload_en(preload_en && bank_b),
        .preload_addr(preload_addr),
        .preload_data(preload_data),
        .program_length(program_length_b),
        .extended(1'b1),
        .run(run && split),
        .pin_in(input_b),
        .feedback_enable(split && feedback_select[3:2] != 0),
        .feedback_status(feedback_b),
        .pin_out(out_b),
        .pin_oe(oe_b),
        .event_tags(event_tags_b)
    );

    vicarius_timing_rule rule_a (
        .clk(clk), .clear(!rst_n || run), .tags({event_tags_b, event_tags}),
        .start_mask(rule_config[15:0]), .stop_mask(rule_config[31:16]),
        .minimum(rule_config[55:32]), .maximum(rule_config[79:56]),
        .status(rule_status_a), .overlap(rule_overlap_a)
    );
    vicarius_timing_rule rule_b (
        .clk(clk), .clear(!rst_n || run), .tags({event_tags_b, event_tags}),
        .start_mask(rule_config[95:80]), .stop_mask(rule_config[111:96]),
        .minimum(rule_config[135:112]), .maximum(rule_config[159:136]),
        .status(rule_status_b), .overlap(rule_overlap_b)
    );

    // Source-cycle epoch: launch is cycle zero. At edge E+1 the recorder
    // sees the registered markers emitted at E and the corresponding cycle.
    reg [31:0] trace_cycle;
    always @(posedge clk) begin
        if (!rst_n || run)
            trace_cycle <= 32'd0;
        else if ((event_active || waveform_active) && !(&trace_cycle))
            trace_cycle <= trace_cycle + 32'd1;
    end
`ifdef VICARIUS_INCLUDE_WAVE
    // Independent physical-input synchronizer, before virtual input substitution.
    (* async_reg = "true" *) reg [7:0] trace_meta, trace_sync;
    always @(posedge clk) begin
        if (!rst_n) begin
            trace_meta <= 0;
            trace_sync <= 0;
        end else begin
            trace_meta <= uio_in;
            trace_sync <= trace_meta;
        end
    end
    vicarius_waveform_recorder waveform_recorder (
        .clk(clk), .rst_n(rst_n), .run(run), .enable(waveform_enable),
        .cycle(trace_cycle), .config_bits(waveform_config),
        .tags({event_tags_b, event_tags}), .pins_in(trace_sync),
        .pins_out(uio_out), .pins_oe(uio_oe),
        .rule_status({rule_status_b, rule_status_a}),
        .cmd_valid(trace_cmd_valid && trace_bank), .cmd(trace_cmd), .cmd_ready(wave_ready),
        .read_mode(wave_read_mode), .reply(wave_reply), .active(waveform_active)
    );
`else
    assign wave_ready = 1'b1;
    assign wave_read_mode = 1'b0;
    assign wave_reply = 4'd0;
    assign waveform_active = 1'b0;
`endif
`ifdef VICARIUS_INCLUDE_EVENT
    vicarius_event_recorder event_recorder (
        .clk(clk), .rst_n(rst_n), .run(run), .enable(event_enable),
        .cycle(trace_cycle), .tags({event_tags_b, event_tags}),
        .cmd_valid(trace_cmd_valid && !trace_bank), .cmd(trace_cmd), .cmd_ready(event_ready),
        .read_mode(event_read_mode), .reply(event_reply), .active(event_active)
    );
`else
    assign event_ready = 1'b1;
    assign event_read_mode = 1'b0;
    assign event_reply = 4'd0;
    assign event_active = 1'b0;
`endif

    // Lane B's local pins 0/1 map to physical 6/7 in both split modes.
    // Local pins 2/3 additionally map to physical 4/5 in balanced mode.
    assign uio_out = {split ? out_b[1:0] : out_a[7:6],
                      balanced ? out_b[3:2] : out_a[5:4], out_a[3:0]};
    assign uio_oe  = {split ? oe_b[1:0] : oe_a[7:6],
                      balanced ? oe_b[3:2] : oe_a[5:4], oe_a[3:0]};

    // Select a nibble of the registered marker for pin-level verification.
    // Legacy words have zero tags. The selector never affects execution.
    wire [7:0] selected_tags = split && ui_in[6] ? event_tags_b : event_tags;
    wire [2:0] selected_rule = ui_in[6] ? {rule_overlap_b, rule_status_b} :
                                          {rule_overlap_a, rule_status_a};
    assign uo_out = {selected_rule, trace_read_mode ? trace_reply :
                     (ui_in[5] ? selected_tags[7:4] : selected_tags[3:0]), ack};
    wire _unused = &{1'b0, ena, ui_in[7], out_b[7:4], oe_b[7:4], waveform_enable, waveform_config, event_enable
`ifdef VICARIUS_NO_EVENT_RECORDER
                    , trace_cmd_valid, trace_cmd, event_active, waveform_active
`endif
                    };

endmodule

`ifdef VICARIUS_INCLUDE_EVENT
`undef VICARIUS_INCLUDE_EVENT
`endif
`ifdef VICARIUS_INCLUDE_WAVE
`undef VICARIUS_INCLUDE_WAVE
`endif
