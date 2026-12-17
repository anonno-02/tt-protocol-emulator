// Buffered serial transfer with a generated clock, external clock, or timed bits.
module vicarius_burst (
    input  wire        clk,
    input  wire        clear,
    input  wire        start,
    input  wire        timed_tx,
    input  wire        timed_rx,
    input  wire        external_clock,
    input  wire        nrzi,
    input  wire        usb_stuff,
    input  wire        usb_frame,
    input  wire        rx_recover,
    input  wire        crc_enabled, crc5,
    input  wire [11:0] period,
    input  wire [2:0]  clock_pin, tx_pin, rx_pin,
    input  wire        idle_high, sample_trailing, lsb_first,
    input  wire [5:0]  first_addr, length_minus_one,
    input  wire [7:0]  pad_in,
    input  wire [7:0]  previous_pad_in,
    input  wire [7:0]  data_in,
    output reg         active,
    output wire        done,
    output reg         stuff_error,
    output reg         crc_error,
    output reg         frame_error,
    output wire [5:0]  read_addr,
    output wire        store_byte,
    output reg  [5:0]  write_addr,
    output wire [7:0]  data_out,
    output wire [7:0]  pin_mask, pin_levels, pin_enables
);
    reg [11:0] cycles_left;
    reg [5:0] bytes_left_minus_one;
    reg [2:0] bit_index;
    reg trailing, finishing;
    reg [7:0] tx_shift, rx_shift;
    reg tx_on_leading_edge;
    reg nrzi_level;
    reg [2:0] consecutive_ones;
    reg final_stuff_pending;
    reg [1:0] prefix_bytes_left;
    reg [4:0] crc_bits_left;
    reg [15:0] crc_shift;
    reg waiting_for_sync;
    reg [1:0] eop_phase;

    wire rx_level = pad_in[rx_pin];
    wire rx_other = pad_in[clock_pin];
    wire rx_differential = rx_level != rx_other;
    wire rx_se0 = !rx_level && !rx_other;
    wire rx_j = rx_differential && rx_level == idle_high;
    wire rx_transition = rx_level != previous_pad_in[rx_pin];
    wire [11:0] half_period = {1'b0, period[11:1]} + {11'd0, period[0]};
    wire [11:0] quarter_period = {2'b0, period[11:2]};
    // Between samples, the expected edge is halfway through the countdown.
    // Ignore transitions close to either sample, where phase reset could skip a bit.
    wire rx_edge_window = cycles_left >= quarter_period && cycles_left < period - quarter_period;
    wire rx_start = usb_frame ? rx_differential && !rx_j : rx_level != idle_high;
    wire edge_in_data = eop_phase == 2'd0 && rx_transition && (!usb_frame || rx_differential);
    wire edge_into_se0 = eop_phase == 2'd1 && rx_se0 &&
                         (previous_pad_in[rx_pin] || previous_pad_in[clock_pin]);
    wire align_rx = rx_recover && (waiting_for_sync ? rx_start :
                                  rx_edge_window && (edge_in_data || edge_into_se0));

    wire clock_level = pad_in[clock_pin];
    wire external_edge = clock_level != previous_pad_in[clock_pin] &&
                         clock_level == (idle_high ^ !trailing);
    wire tick = active && !finishing && !waiting_for_sync &&
                (external_clock ? external_edge : cycles_left == 12'd0);
    wire last_bit = bit_index == 3'd7;
    wire last_byte = bytes_left_minus_one == 6'd0;
    wire timed = timed_tx || timed_rx;
    wire stuff_slot = usb_stuff && consecutive_ones == 3'd6;
    wire data_tick = tick && eop_phase == 2'd0;
    wire bad_line = usb_frame && timed_rx && !rx_differential;
    wire bit_done = data_tick && !bad_line && !stuff_slot && (timed || trailing);
    wire in_crc = crc_bits_left != 5'd0;
    wire last_payload_bit = last_byte && (crc5 ? bit_index == 3'd2 : last_bit);
    wire stream_end = in_crc ? crc_bits_left == 5'd1 : last_payload_bit && !crc_enabled;
    wire byte_done = bit_done && !in_crc && (last_bit || last_payload_bit);
    wire tx_bit = lsb_first ? tx_shift[0] : tx_shift[7];
    wire first_tx_bit = lsb_first ? data_in[0] : data_in[7];
    wire next_payload_bit = last_bit ? first_tx_bit : (lsb_first ? tx_shift[1] : tx_shift[6]);
    wire rx_bit = nrzi ? rx_level == nrzi_level : rx_level;
    wire payload_bit = timed_tx ? tx_bit : rx_bit;
    wire [15:0] crc_seed = crc5 ? 16'h001F : 16'hFFFF;
    wire [15:0] crc_poly = crc5 ? 16'h0014 : 16'hA001;
    // Reflected CRC state consumes unstuffed bits in wire order. SYNC and PID bypass it.
    wire [15:0] crc_step = {1'b0, crc_shift[15:1]} ^
                           ((crc_shift[0] ^ payload_bit) ? crc_poly : 16'd0);
    wire [15:0] crc_after_payload = prefix_bytes_left == 2'd0 ? crc_step : crc_shift;
    wire tx_serial_bit = in_crc ? crc_shift[0] : tx_bit;
    wire next_tx_bit = in_crc ? crc_shift[1] :
                       last_payload_bit && crc_enabled ? !crc_after_payload[0] : next_payload_bit;
    wire serial_bit = timed_tx ? tx_serial_bit : rx_bit;
    wire stuff_next = usb_stuff && consecutive_ones == 3'd5 && serial_bit;
    wire bad_stuff_bit = timed_rx && stuff_slot && rx_bit;
    wire [7:0] shifted_rx = lsb_first ? {rx_bit, rx_shift[7:1]} :
                                         {rx_shift[6:0], rx_bit};
    wire bad_header = usb_frame && timed_rx && byte_done &&
                      ((prefix_bytes_left == 2'd2 && shifted_rx != 8'h80) ||
                       (prefix_bytes_left == 2'd1 && (shifted_rx[7:4] ^ shifted_rx[3:0]) != 4'hF));
    wire [7:0] captured_byte = !stuff_slot && (timed_rx || sample_trailing) ? shifted_rx : rx_shift;
    wire [7:0] clock_mask = 8'b1 << clock_pin;
    wire [7:0] tx_mask = 8'b1 << tx_pin;
    wire [7:0] rx_mask = 8'b1 << rx_pin;
    wire [7:0] timed_tx_mask = nrzi ? (tx_mask | clock_mask) : tx_mask;

    assign done = finishing;
    // Look ahead throughout each byte so the buffer read settles before the
    // edge that loads the next TX byte and commits the current RX byte.
    assign read_addr = active ? write_addr + 6'd1 : first_addr;
    // A final byte with no CRC trailer commits after any required trailing stuff bit.
    assign store_byte = !timed_tx && !bad_header && ((byte_done && !(stream_end && stuff_next)) ||
                                     (data_tick && !bad_line && stuff_slot && final_stuff_pending &&
                                      !crc_enabled && !bad_stuff_bit));
    assign data_out = crc5 && last_payload_bit ? {5'd0, captured_byte[7:5]} : captured_byte;
    assign pin_mask = timed_rx ? (rx_mask | (usb_frame ? clock_mask : 8'd0)) :
                      timed_tx ? (finishing ? 8'd0 : timed_tx_mask) : (clock_mask | tx_mask | rx_mask);
    assign pin_enables = timed_rx ? 8'd0 :
                         timed_tx ? timed_tx_mask :
                         external_clock ? tx_mask : (clock_mask | tx_mask);
    assign pin_levels = nrzi && timed_tx ?
                        (eop_phase == 2'd0 ? (nrzi_level ? tx_mask : clock_mask) :
                         eop_phase == 2'd3 ? (idle_high ? tx_mask : clock_mask) : 8'd0) :
                        (((idle_high ^ trailing) && !timed && !external_clock ? clock_mask : 8'd0) |
                         (!timed_rx && (sample_trailing && !timed_tx ? tx_on_leading_edge : tx_bit) ?
                          tx_mask : 8'd0));

    always @(posedge clk) begin
        if (clear) begin
            active <= 1'b0;
            cycles_left <= 12'd0;
            bytes_left_minus_one <= 6'd0;
            bit_index <= 3'd0;
            trailing <= 1'b0;
            finishing <= 1'b0;
            tx_shift <= 8'd0;
            rx_shift <= 8'd0;
            tx_on_leading_edge <= 1'b0;
            nrzi_level <= 1'b0;
            consecutive_ones <= 3'd0;
            final_stuff_pending <= 1'b0;
            prefix_bytes_left <= 2'd0;
            crc_bits_left <= 5'd0;
            crc_shift <= 16'd0;
            stuff_error <= 1'b0;
            crc_error <= 1'b0;
            frame_error <= 1'b0;
            eop_phase <= 2'd0;
            waiting_for_sync <= 1'b0;
            write_addr <= 6'd0;
        end else if (start) begin
            active <= 1'b1;
            // Fixed-phase RX starts its first half period when the burst begins.
            cycles_left <= (timed_rx ? half_period : period) - 12'd1;
            waiting_for_sync <= rx_recover;
            bytes_left_minus_one <= length_minus_one;
            bit_index <= 3'd0;
            trailing <= 1'b0;
            finishing <= 1'b0;
            tx_shift <= data_in;
            rx_shift <= 8'd0;
            tx_on_leading_edge <= first_tx_bit;
            nrzi_level <= idle_high ^ (nrzi && timed_tx && !first_tx_bit);
            consecutive_ones <= 3'd0;
            final_stuff_pending <= 1'b0;
            prefix_bytes_left <= 2'd2;
            crc_bits_left <= 5'd0;
            crc_shift <= crc_seed;
            stuff_error <= 1'b0;
            crc_error <= 1'b0;
            frame_error <= 1'b0;
            eop_phase <= 2'd0;
            write_addr <= first_addr;
        end else if (finishing) begin
            // Keep clocked data driven through the final sampling edge.
            active <= 1'b0;
            finishing <= 1'b0;
        end else if (active) begin
            if (align_rx) begin
                cycles_left <= half_period - 12'd1;
                waiting_for_sync <= 1'b0;
            end else if (!tick) begin
                if (!external_clock && !waiting_for_sync)
                    cycles_left <= cycles_left - 12'd1;
            end else begin
                cycles_left <= period - 12'd1;
                if (eop_phase != 2'd0) begin
                    // TX drives SE0, SE0, J. RX checks the same sequence at bit centers.
                    if (timed_rx && !(eop_phase == 2'd3 ? rx_j : rx_se0)) begin
                        frame_error <= 1'b1;
                        finishing <= 1'b1;
                    end else begin
                        eop_phase <= eop_phase + 2'd1;
                        finishing <= eop_phase == 2'd3;
                    end
                end else if (bad_line || bad_header) begin
                    frame_error <= 1'b1;
                    finishing <= 1'b1;
                end else begin
                    trailing <= !timed && !trailing;
                    if (usb_stuff)
                        consecutive_ones <= stuff_slot || !serial_bit ? 3'd0 : consecutive_ones + 3'd1;
                    if (nrzi) begin
                        if (timed_rx)
                            nrzi_level <= rx_level;
                        else if (stuff_slot && !final_stuff_pending)
                            nrzi_level <= nrzi_level ^ !tx_serial_bit;
                        else if (stuff_next)
                            nrzi_level <= !nrzi_level;
                        else if (!stuff_slot && !stream_end)
                            nrzi_level <= nrzi_level ^ !next_tx_bit;
                    end
                    if (!timed_tx) begin
                        if (!stuff_slot && !in_crc && (timed_rx || trailing == sample_trailing))
                            rx_shift <= shifted_rx;
                        if (!trailing)
                            tx_on_leading_edge <= tx_bit;
                    end
                    if (stuff_slot && (final_stuff_pending || bad_stuff_bit)) begin
                        if (usb_frame && !bad_stuff_bit)
                            eop_phase <= 2'd1;
                        else
                            finishing <= 1'b1;
                        stuff_error <= bad_stuff_bit;
                    end
                    if (bit_done) begin
                        if (stream_end) begin
                            if (usb_frame && !stuff_next)
                                eop_phase <= 2'd1;
                            else
                                finishing <= !stuff_next;
                            final_stuff_pending <= stuff_next;
                        end
                        if (in_crc) begin
                            crc_bits_left <= crc_bits_left - 5'd1;
                            crc_shift <= {1'b0, crc_shift[15:1]};
                            crc_error <= crc_error || (timed_rx && rx_bit != crc_shift[0]);
                        end else begin
                            bit_index <= bit_index + 3'd1;
                            if (byte_done && prefix_bytes_left != 2'd0)
                                prefix_bytes_left <= prefix_bytes_left - 2'd1;
                            if (crc_enabled) begin
                                if (last_payload_bit) begin
                                    // Use the same register to send or compare the complemented trailer.
                                    crc_bits_left <= crc5 ? 5'd5 : 5'd16;
                                    crc_shift <= ~crc_after_payload;
                                end else if (prefix_bytes_left == 2'd0) begin
                                    crc_shift <= crc_step;
                                end
                            end
                            if (last_bit && !last_byte) begin
                                bytes_left_minus_one <= bytes_left_minus_one - 6'd1;
                                write_addr <= write_addr + 6'd1;
                                tx_shift <= data_in;
                            end else if (!last_payload_bit) begin
                                tx_shift <= lsb_first ? {1'b0, tx_shift[7:1]} :
                                                        {tx_shift[6:0], 1'b0};
                            end
                        end
                    end
                end
            end
        end
    end
endmodule
