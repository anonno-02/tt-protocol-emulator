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

    wire ack, run, tx_out, tx_oe, write_en;
    wire [3:0] write_addr;
    wire [4:0] program_length;
    wire [23:0] write_data;

    vicarius_loader loader (
        .clk(clk),
        .rst_n(rst_n),
        .data(ui_in[3:0]),
        .req(ui_in[4]),
        .ack(ack),
        .write_en(write_en),
        .write_addr(write_addr),
        .write_data(write_data),
        .program_length(program_length),
        .run(run)
    );

    vicarius_engine engine (
        .clk(clk),
        .rst_n(rst_n),
        .write_en(write_en),
        .write_addr(write_addr),
        .write_data(write_data),
        .program_length(program_length),
        .run(run),
        .pin_in(uio_in[1:0]),
        .tx_out(tx_out),
        .tx_oe(tx_oe)
    );

    assign uo_out  = {7'b0, ack};
    assign uio_out = {7'b0, tx_out};
    assign uio_oe  = {7'b0, tx_oe};

    wire _unused = &{1'b0, ena, ui_in[7:5], uio_in[7:2]};

endmodule
