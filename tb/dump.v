// Included only by `make wave`: writes the waveform of the testbench to build/uart.vcd.
module dump;
    initial begin
        $dumpfile("build/uart.vcd");
        $dumpvars(0, tb_uart);
    end
endmodule
