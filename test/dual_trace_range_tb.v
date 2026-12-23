`timescale 1ns/1ps
// Both banks observe exactly the same final source cycles. Read through
// independent command state machines after saturation.
module dual_trace_range_tb;
    reg clk=0, rst_n=0, run=0;
    reg [31:0] cycle=0;
    reg [15:0] tags=0;
    reg ev_valid=0, wave_valid=0;
    reg [3:0] cmd=0;
    wire ev_active,wave_active,ev_ready,wave_ready,ev_mode,wave_mode;
    wire [3:0] ev_reply,wave_reply;
    always #8.333 clk=~clk;
    vicarius_event_recorder events (
        .clk(clk),.rst_n(rst_n),.run(run),.enable(1'b1),.cycle(cycle),.tags(tags),
        .cmd_valid(ev_valid),.cmd(cmd),.cmd_ready(ev_ready),.read_mode(ev_mode),
        .reply(ev_reply),.active(ev_active)
    );
    vicarius_waveform_recorder waveform (
        .clk(clk),.rst_n(rst_n),.run(run),.enable(1'b1),.cycle(cycle),
        .config_bits(60'h000000000100000),.tags(tags),.pins_in(8'h12),
        .pins_out(8'h34),.pins_oe(8'h56),.rule_status(4'h9),
        .cmd_valid(wave_valid),.cmd(cmd),.cmd_ready(wave_ready),.read_mode(wave_mode),
        .reply(wave_reply),.active(wave_active)
    );
    task command(input bank,input [3:0] c,output [3:0] value);
        begin
            @(negedge clk);cmd=c;ev_valid=!bank;wave_valid=bank;
            while(!(bank?wave_ready:ev_ready)) @(negedge clk);
            value=bank?wave_reply:ev_reply;
            @(negedge clk);ev_valid=0;wave_valid=0;
        end
    endtask
    task read_word(input bank,input [3:0] c,output [31:0] value);
        reg [3:0] n;
        integer i;
        begin
            command(bank,c,n);value={28'd0,n};
            for(i=1;i<8;i=i+1) begin
                command(bank,4'hD,n);value[i*4 +:4]=n;
            end
        end
    endtask
    reg [31:0] eh,ee,e1,e2,wh,we,wt,wf,wc,w1,w2;
    initial begin
        repeat(3) @(negedge clk);rst_n=1;run=1;
        @(negedge clk);run=0;cycle=32'hfffffffe;tags=1;
        @(negedge clk);cycle=32'hffffffff;tags=2;
        @(negedge clk);cycle=0;tags=3;
        if(ev_active || wave_active) $fatal(1,"Capture did not freeze at range");
        read_word(0,4'hC,eh);read_word(1,4'hC,wh);
        read_word(0,4'hD,ee);read_word(1,4'hD,we);
        read_word(0,4'hD,e1);read_word(1,4'hD,wt);
        read_word(0,4'hD,e2);read_word(1,4'hD,wf);
        read_word(1,4'hD,wc);read_word(1,4'hD,w1);read_word(1,4'hD,w2);
        if(eh!==32'h00020901 || ee!==32'hffffffff || e1!==32'h00000001 || e2!==32'h00010002 ||
           wh!==32'h00021f02 || we!==ee || wt!==32'hfffffffe || wf!==wt ||
           w1!==32'h19563412 || w2!==32'h09563412)
            $fatal(1,"Corrupt range readback: %h %h %h %h / %h %h %h %h %h %h",eh,ee,e1,e2,wh,we,wt,wf,w1,w2);
        $display("PASS: both banks share final epoch, freeze and interleaved readback");$finish;
    end
    initial begin #100000;$fatal(1,"Timeout");end
endmodule
