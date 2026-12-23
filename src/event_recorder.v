// One record per source cycle. Capture never stalls either protocol engine.
module vicarius_event_recorder (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        run,
    input  wire        enable,
    input  wire [31:0] cycle,
    input  wire [15:0] tags,
    input  wire        cmd_valid,
    input  wire [3:0]  cmd,
    output wire        cmd_ready,
    output reg         read_mode,
    output reg  [3:0]  reply,
    output reg         active
);
    localparam [1:0] IDLE=2'd0, FETCH=2'd1, LATCH=2'd2, RESPOND=2'd3;
    localparam [1:0] HEADER=2'd0, END_CYCLE=2'd1, RECORDS=2'd2, EOF_STREAM=2'd3;
    localparam [3:0] STOP=4'hB, BEGIN_READ=4'hC, NEXT=4'hD, EXIT_READ=4'hE;

    reg [1:0] command_state, stream_phase;
    reg [8:0] count;
    reg [15:0] delta;
    reg lost, range_exhausted;
    reg [31:0] end_cycle;
    reg [8:0] record_index;
    reg [2:0] nibble_index;
    reg [27:0] shift;
    wire full = count == 9'd256;
    wire due = |tags || delta == 16'hffff;
    wire stop = cmd_valid && command_state == IDLE && cmd == STOP;
    wire range_limit = &cycle;
    wire write_en = rst_n && active && due && !full;
    wire read_en = rst_n && command_state == FETCH && !active;
    wire [7:0] address = write_en ? count[7:0] : record_index[7:0];
    wire [31:0] word_in = {delta, tags};
    wire [31:0] word_out;
    wire [7:0] flags = {4'd0, range_exhausted, lost, full, enable};
    wire [31:0] header = {7'd0, count, flags, 8'd1};
    assign cmd_ready = command_state == RESPOND;

    always @(posedge clk) begin
        if (!rst_n || run) begin
            active <= rst_n && run && enable;
            count <= 9'd0;
            delta <= 16'd0;
            lost <= 1'b0;
            range_exhausted <= 1'b0;
            end_cycle <= 32'd0;
        end else if (active) begin
            // The marker registers describe the previous source edge.
            // An event at the gap limit replaces the empty extension record.
            if (due) begin
                delta <= 16'd1;
                if (full)
                    lost <= 1'b1;
                else
                    count <= count + 9'd1;
            end else
                delta <= delta + 16'd1;
            if (stop || range_limit) begin
                active <= 1'b0;
                end_cycle <= cycle;
                range_exhausted <= range_limit;
            end
        end
    end

`ifdef VICARIUS_INSTRUCTION_SRAM
    RM_IHPSG13_1P_256x32_c2_bm_bist memory (
        .A_CLK(clk), .A_MEN(write_en || read_en),
        .A_WEN(write_en), .A_REN(read_en), .A_ADDR(address),
        .A_DIN(word_in), .A_DLY(1'b1), .A_DOUT(word_out), .A_BM(32'hffffffff),
        .A_BIST_CLK(1'b0), .A_BIST_EN(1'b0), .A_BIST_MEN(1'b0),
        .A_BIST_WEN(1'b0), .A_BIST_REN(1'b0), .A_BIST_ADDR(8'd0),
        .A_BIST_DIN(32'd0), .A_BIST_BM(32'd0)
    );
`else
    reg [31:0] memory [0:255];
    reg [31:0] read_word;
    always @(posedge clk) begin
        if (write_en)
            memory[address] <= word_in;
        else if (read_en)
            read_word <= memory[address];
    end
    assign word_out = read_word;
`endif

    // The host owns the read port only after the recorder is frozen. Each
    // request advances by one nibble, and ACK is delayed for synchronous SRAM.
    always @(posedge clk) begin
        if (!rst_n || run) begin
            command_state <= IDLE;
            stream_phase <= EOF_STREAM;
            read_mode <= 1'b0;
            reply <= 4'd0;
            shift <= 28'd0;
            record_index <= 9'd0;
            nibble_index <= 3'd0;
        end else begin
            case (command_state)
                IDLE: if (cmd_valid) begin
                    command_state <= RESPOND;
                    case (cmd)
                        BEGIN_READ: begin
                            read_mode <= 1'b1;
                            nibble_index <= 3'd0;
                            record_index <= 9'd0;
                            stream_phase <= active ? EOF_STREAM : HEADER;
                            reply <= active ? 4'd0 : header[3:0];
                            shift <= active ? 28'd0 : header[31:4];
                        end
                        NEXT: if (read_mode && stream_phase != EOF_STREAM) begin
                            if (nibble_index != 3'd7) begin
                                reply <= shift[3:0];
                                shift <= {4'd0, shift[27:4]};
                                nibble_index <= nibble_index + 3'd1;
                            end else if (stream_phase == HEADER) begin
                                stream_phase <= END_CYCLE;
                                reply <= end_cycle[3:0];
                                shift <= end_cycle[31:4];
                                nibble_index <= 3'd0;
                            end else if (record_index < count) begin
                                stream_phase <= RECORDS;
                                command_state <= FETCH;
                            end else begin
                                stream_phase <= EOF_STREAM;
                                reply <= 4'd0;
                            end
                        end else
                            reply <= 4'd0;
                        EXIT_READ: begin
                            read_mode <= 1'b0;
                            stream_phase <= EOF_STREAM;
                            reply <= 4'd0;
                        end
                        default: ; // STOP freezes capture; other commands have no effect.
                    endcase
                end
                FETCH: command_state <= LATCH;
                LATCH: begin
                    reply <= word_out[3:0];
                    shift <= word_out[31:4];
                    nibble_index <= 3'd0;
                    record_index <= record_index + 9'd1;
                    command_state <= RESPOND;
                end
                RESPOND: command_state <= IDLE;
            endcase
        end
    end
endmodule
