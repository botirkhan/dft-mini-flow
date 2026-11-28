// -----------------------------------------------------------------------------
// tb_scan.sv -- replays the ATPG patterns on the scan-inserted gate netlist
//
// Protocol per pattern: scan_en=1, shift the load vector in (while the previous
// pattern's capture is shifted out and compared), scan_en=0, apply the primary
// inputs, compare primary outputs, pulse one capture clock. A chain flush test
// (0011... through the whole chain) runs first.
//
// With +FAULTS [+STRIDE=k] it then injects every (k-th) stuck-at fault from build/fault_inject.svh
// one at a time (force/release on the netlist wire), replays the patterns until
// the first mismatch, and compares "detected or not" against the Python fault
// simulator's prediction in fault_expect.mem.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps
`include "scan_params.svh"
module tb_scan;
    reg clk = 1'b0;
    reg scan_en = 1'b0, scan_in = 1'b0;
    reg  [`NPI-1:0] pi_vec = '0;
    wire [`NPO-1:0] po_vec;
    wire scan_out;

    `include "scan_dut.svh"
    `include "fault_inject.svh"

    reg [`NPI-1:0]    m_pi   [0:`NPAT-1];
    reg [`NCHAIN-1:0] m_load [0:`NPAT-1];
    reg [`NPO-1:0]    m_po   [0:`NPAT-1];
    reg [`NCHAIN-1:0] m_cap  [0:`NPAT-1];
    reg               m_exp  [0:`NFAULT-1];

    integer checks = 0, errors = 0;
    integer stop_first = 0;
    integer verbose = 1;

    task tick;
        begin
            #5 clk = 1'b1;
            #5 clk = 1'b0;
        end
    endtask

    task check_bit(input got, input exp, input [8*24-1:0] what, input integer p, input integer i);
        begin
            checks = checks + 1;
            if (got !== exp) begin
                errors = errors + 1;
                if (verbose && errors <= 10)
                    $display("MISMATCH %0s pattern %0d bit %0d: got %b exp %b", what, p, i, got, exp);
            end
        end
    endtask

    // chain flush: shift 0011 repeating; scan_out must replay it NCHAIN cycles later
    task flush_test;
        integer t;
        reg b, e;
        begin
            scan_en = 1'b1;
            for (t = 0; t < `NCHAIN + 16; t = t + 1) begin
                b = (t >> 1) & 1;
                scan_in = b;
                #1;
                if (t >= `NCHAIN) begin
                    e = ((t - `NCHAIN) >> 1) & 1;
                    check_bit(scan_out, e, "flush", -1, t);
                end
                tick;
                if (stop_first && errors) t = `NCHAIN + 16;
            end
        end
    endtask

    task run_patterns;
        integer p, t, i;
        begin
            flush_test;
            for (p = 0; p < `NPAT && !(stop_first && errors); p = p + 1) begin
                scan_en = 1'b1;
                for (t = 0; t < `NCHAIN; t = t + 1) begin
                    scan_in = m_load[p][`NCHAIN-1-t];
                    #1;
                    if (p > 0) check_bit(scan_out, m_cap[p-1][`NCHAIN-1-t], "unload", p-1, `NCHAIN-1-t);
                    tick;
                end
                scan_en = 1'b0;
                pi_vec  = m_pi[p];
                #1;
                for (i = 0; i < `NPO; i = i + 1)
                    check_bit(po_vec[i], m_po[p][i], "po", p, i);
                tick;                                   // capture
            end
            scan_en = 1'b1;
            for (t = 0; t < `NCHAIN && !(stop_first && errors); t = t + 1) begin
                scan_in = 1'b0;
                #1;
                check_bit(scan_out, m_cap[`NPAT-1][`NCHAIN-1-t], "unload", `NPAT-1, `NCHAIN-1-t);
                tick;
            end
        end
    endtask

    integer f, det, agree, disagree, ndet, nexp, fault_mode, stride, ninj, good_errors, good_checks;
    initial begin
        $readmemb("pat_pi.mem",   m_pi);
        $readmemb("pat_load.mem", m_load);
        $readmemb("pat_po.mem",   m_po);
        $readmemb("pat_cap.mem",  m_cap);
        $readmemb("fault_expect.mem", m_exp);
        fault_mode = $test$plusargs("FAULTS");
        disagree = 0;
        if (!$value$plusargs("STRIDE=%d", stride)) stride = 1;   // inject every stride-th fault

        // ---- fault-free replay ----
        run_patterns;
        good_errors = errors; good_checks = checks;
        $display("SCAN_RESULT patterns=%0d chain=%0d checks=%0d mismatches=%0d",
                 `NPAT, `NCHAIN, checks, errors);

        // ---- fault injection campaign ----
        if (fault_mode) begin
            agree = 0; disagree = 0; ndet = 0; nexp = 0; ninj = 0;
            stop_first = 1; verbose = 0;
            for (f = 0; f < `NFAULT; f = f + stride) begin
                errors = 0;
                ninj = ninj + 1;
                inject_fault(f);
                run_patterns;
                release_fault(f);
                det = (errors > 0);
                ndet = ndet + det;
                nexp = nexp + m_exp[f];
                if (det == m_exp[f]) agree = agree + 1;
                else begin
                    disagree = disagree + 1;
                    if (disagree <= 20) $display("DISAGREE fault %0d: xsim detected=%0d predicted=%0d", f, det, m_exp[f]);
                end
            end
            $display("FAULT_RESULT injected=%0d detected=%0d predicted=%0d agree=%0d disagree=%0d",
                     ninj, ndet, nexp, agree, disagree);
        end
        if (good_errors == 0 && disagree == 0) $display("TEST PASSED");
        else                  $display("TEST FAILED");
        $finish;
    end
endmodule
