`timescale 1ns/1ps
module waveform_recorder_range_tb;
    reg clk=0, rst_n=0, run=0, cmd_valid=0;
    reg [31:0] cycle=0;
    reg [15:0] tags=0;
    reg [3:0] cmd=0;
    wire active, ready, read_mode;
    wire [3:0] reply;
    always #8.333 clk=~clk;
    vicarius_waveform_recorder dut (
        .clk(clk),.rst_n(rst_n),.run(run),.enable(1'b1),.cycle(cycle),
        .config_bits(60'h000000000100000),.tags(tags),.pins_in(8'h12),
        .pins_out(8'h34),.pins_oe(8'h56),.rule_status(4'h9),
        .cmd_valid(cmd_valid),.cmd(cmd),.cmd_ready(ready),.read_mode(read_mode),
        .reply(reply),.active(active)
    );
    task command(input [3:0] c,output [3:0] value);
        begin
            @(negedge clk);cmd=c;cmd_valid=1;
            while(!ready) @(negedge clk);
            value=reply;
            @(negedge clk);cmd_valid=0;
        end
    endtask
    task read_word(input [3:0] c,output [31:0] value);
        reg [3:0] n;
        integer i;
        begin
            command(c,n);value={28'd0,n};
            for(i=1;i<8;i=i+1) begin
                command(4'hD,n);value[i*4 +:4]=n;
            end
        end
    endtask
    reg[31:0] header,last,trig,first,cfg,w1,w2;
    initial begin
        repeat(3) @(negedge clk);
        rst_n=1;run=1;
        @(negedge clk);run=0;cycle=32'hfffffffe;tags=1;
        @(negedge clk);cycle=32'hffffffff;tags=0;
        @(negedge clk);cycle=0;
        if(active) $fatal(1,"Did not stop at range");
        read_word(4'hC,header);read_word(4'hD,last);read_word(4'hD,trig);
        read_word(4'hD,first);read_word(4'hD,cfg);
        read_word(4'hD,w1);read_word(4'hD,w2);
        if(header!==32'h00021f02 || last!==32'hffffffff ||
           trig!==32'hfffffffe || first!==32'hfffffffe ||
           w1!==32'h19563412 || w2!==32'h09563412)
            $fatal(1,"Range metadata/data %h %h %h %h %h %h %h",header,last,trig,first,cfg,w1,w2);
        $display("PASS: range stop, final samples, frozen pointer");$finish;
    end
    initial begin #100000;$fatal(1,"Timeout");end
endmodule
