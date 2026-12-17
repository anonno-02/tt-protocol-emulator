// Buffered serial transfer with a generated clock, external clock, or timed TX.
module vicarius_burst (
    input  wire        clk,
    input  wire        clear,
    input  wire        start,
    input  wire        timed_tx,
    input  wire        external_clock,
    input  wire [11:0] period,
    input  wire [2:0]  clock_pin, tx_pin, rx_pin,
    input  wire        idle_high, sample_trailing, lsb_first,
    input  wire [5:0]  first_addr, length_minus_one,
    input  wire [7:0]  pad_in,
    input  wire [7:0]  previous_pad_in,
    input  wire [7:0]  data_in,
    output reg         active,
    output wire        done,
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

    wire clock_level = pad_in[clock_pin];
    wire external_edge = clock_level != previous_pad_in[clock_pin] &&
                         clock_level == (idle_high ^ !trailing);
    wire tick = active && !finishing && (external_clock ? external_edge : cycles_left == 12'd0);
    wire last_bit = bit_index == 3'd7;
    wire last_byte = bytes_left_minus_one == 6'd0;
    wire bit_done = tick && (timed_tx || trailing);
    wire byte_done = bit_done && last_bit;
    wire tx_bit = lsb_first ? tx_shift[0] : tx_shift[7];
    wire rx_bit = pad_in[rx_pin];
    wire [7:0] shifted_rx = lsb_first ? {rx_bit, rx_shift[7:1]} :
                                         {rx_shift[6:0], rx_bit};
    wire [7:0] clock_mask = 8'b1 << clock_pin;
    wire [7:0] tx_mask = 8'b1 << tx_pin;
    wire [7:0] rx_mask = 8'b1 << rx_pin;

    assign done = finishing;
    // Look ahead throughout each byte so the buffer read settles before the
    // edge that loads the next TX byte and commits the current RX byte.
    assign read_addr = active ? write_addr + 6'd1 : first_addr;
    assign store_byte = byte_done && !timed_tx;
    assign data_out = sample_trailing ? shifted_rx : rx_shift;
    assign pin_mask = timed_tx ? (finishing ? 8'd0 : tx_mask) : (clock_mask | tx_mask | rx_mask);
    assign pin_enables = timed_tx || external_clock ? tx_mask : (clock_mask | tx_mask);
    assign pin_levels = ((idle_high ^ trailing) && !timed_tx && !external_clock ? clock_mask : 8'd0) |
                        ((sample_trailing && !timed_tx ? tx_on_leading_edge : tx_bit) ?
                         tx_mask : 8'd0);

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
            write_addr <= 6'd0;
        end else if (start) begin
            active <= 1'b1;
            cycles_left <= period - 12'd1;
            bytes_left_minus_one <= length_minus_one;
            bit_index <= 3'd0;
            trailing <= 1'b0;
            finishing <= 1'b0;
            tx_shift <= data_in;
            rx_shift <= 8'd0;
            tx_on_leading_edge <= lsb_first ? data_in[0] : data_in[7];
            write_addr <= first_addr;
        end else if (finishing) begin
            // Keep clocked data driven through the final sampling edge.
            active <= 1'b0;
            finishing <= 1'b0;
        end else if (active) begin
            if (!tick) begin
                if (!external_clock)
                    cycles_left <= cycles_left - 12'd1;
            end else begin
                cycles_left <= period - 12'd1;
                trailing <= !timed_tx && !trailing;
                if (!timed_tx) begin
                    if (trailing == sample_trailing)
                        rx_shift <= shifted_rx;
                    if (!trailing)
                        tx_on_leading_edge <= tx_bit;
                end
                if (bit_done) begin
                    bit_index <= bit_index + 3'd1;
                    if (last_bit) begin
                        if (last_byte) begin
                            finishing <= 1'b1;
                        end else begin
                            bytes_left_minus_one <= bytes_left_minus_one - 6'd1;
                            write_addr <= write_addr + 6'd1;
                            tx_shift <= data_in;
                        end
                    end else begin
                        tx_shift <= lsb_first ? {1'b0, tx_shift[7:1]} :
                                                {tx_shift[6:0], 1'b0};
                    end
                end
            end
        end
    end
endmodule
