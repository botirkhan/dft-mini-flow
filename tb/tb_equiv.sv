// -----------------------------------------------------------------------------
// tb_equiv.sv -- scan insertion must not change function.
// Drives the RTL MAC and the scan-inserted gate netlist (scan_en = 0) with the
// same constrained-random stream and compares every output every cycle,
// wherever the RTL value is known (datapath registers have no reset).
// +SEED=<n> +CYCLES=<n>
// -----------------------------------------------------------------------------
`timescale 1ns/1ps
`include "scan_params.svh"
module tb_equiv;
    reg clk = 1'b0;
    reg scan_en = 1'b0, scan_in = 1'b0;
    reg  [`NPI-1:0] pi_vec = '0;
    wire [`NPO-1:0] po_vec;
    wire scan_out;

    `include "scan_dut.svh"

    wire        r_out_valid, r_out_last;
    wire [39:0] r_acc_out;
    mac_pipe ref_mac (
        .clk(clk), .rst(rst), .in_valid(in_valid), .in_first(in_first), .in_last(in_last),
        .in_a(in_a), .in_b(in_b),
        .out_valid(r_out_valid), .out_last(r_out_last), .acc_out(r_acc_out)
    );
    wire [`NPO-1:0] r_po = {r_acc_out, r_out_last, r_out_valid};

    integer seed, seed0, cycles, c, i, checks = 0, errors = 0, results = 0;
    reg need_first;
    reg [15:0] a, b;
    reg v, f, l, r;

    function [15:0] operand(input integer rnd, input integer pick);
        case (pick % 8)
            0: operand = 16'h8000;           // most negative
            1: operand = 16'h7FFF;           // most positive
            2: operand = 16'hFFFF;           // -1
            default: operand = rnd[15:0];
        endcase
    endfunction

    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 1;
        seed0 = seed;
        if (!$value$plusargs("CYCLES=%d", cycles)) cycles = 20000;
        need_first = 1'b1;
        for (c = 0; c < cycles; c = c + 1) begin
            // drive on the falling edge
            r = (c < 3) || (($random(seed) & 255) == 0);
            v = !r && (($random(seed) & 7) < 6);
            f = need_first || (($random(seed) & 7) == 0);
            l = (($random(seed) & 7) == 0);
            a = operand($random(seed), $random(seed) & 15);
            b = operand($random(seed), $random(seed) & 15);
            if (v) need_first = 1'b0;
            pi_vec = {b, a, l, f, v, r};
            #4;
            // compare just before the rising edge
            for (i = 0; i < `NPO; i = i + 1) begin
                if (r_po[i] !== 1'bx) begin
                    checks = checks + 1;
                    if (po_vec[i] !== r_po[i]) begin
                        errors = errors + 1;
                        if (errors <= 10)
                            $display("MISMATCH cycle %0d output bit %0d: gate %b rtl %b", c, i, po_vec[i], r_po[i]);
                    end
                end
            end
            if (r_out_valid === 1'b1) results = results + 1;
            #1 clk = 1'b1;
            #5 clk = 1'b0;
        end
        $display("EQUIV_RESULT seed=%0d cycles=%0d results=%0d checks=%0d mismatches=%0d",
                 seed0, cycles, results, checks, errors);
        if (errors == 0 && checks > 0) $display("TEST PASSED");
        else                           $display("TEST FAILED");
        $finish;
    end
endmodule
