// -----------------------------------------------------------------------------
// tb_tap.sv -- JTAG TAP checks on dft_top
//   1. random TMS walk vs a reference 1149.1 state table (all 32 arcs covered)
//   2. TMS=1 x5 reset from every state; IDCODE is the default instruction
//   3. Capture-IR value 0101, BYPASS 1-bit delay, unused opcode acts as BYPASS
//   4. MBIST through JTAG: start, poll status, pass on good SRAM, fail with a
//      stuck-at bit injected in the SRAM model
// TMS/TDI change 10 ns after the rising TCK edge; TDO is sampled 5 ns before it.
// +SEED=<n>
// -----------------------------------------------------------------------------
`timescale 1ns/1ps
module tb_tap;
    reg clk = 1'b0, rst = 1'b1;
    reg tck = 1'b0, trst_n = 1'b1, tms = 1'b1, tdi = 1'b0;
    wire tdo;
    wire out_valid, out_last;
    wire [39:0] acc_out;
    wire [15:0] host_rdata;

    dft_top dut (
        .clk(clk), .rst(rst),
        .in_valid(1'b0), .in_first(1'b0), .in_last(1'b0), .in_a(16'h0), .in_b(16'h0),
        .out_valid(out_valid), .out_last(out_last), .acc_out(acc_out),
        .host_en(1'b0), .host_we(1'b0), .host_addr(6'h0), .host_wdata(16'h0), .host_rdata(host_rdata),
        .tck(tck), .trst_n(trst_n), .tms(tms), .tdi(tdi), .tdo(tdo)
    );

    always #5 clk = ~clk;                       // 100 MHz functional clock

    localparam [31:0] IDCODE = 32'h10DF_70A3;
    localparam TLR=0, RTI=1, SEL_DR=2, CAP_DR=3, SH_DR=4, EX1_DR=5, PAU_DR=6, EX2_DR=7, UPD_DR=8,
               SEL_IR=9, CAP_IR=10, SH_IR=11, EX1_IR=12, PAU_IR=13, EX2_IR=14, UPD_IR=15;

    function integer next_state(input integer s, input reg m);
        case (s)
            TLR:    next_state = m ? TLR    : RTI;
            RTI:    next_state = m ? SEL_DR : RTI;
            SEL_DR: next_state = m ? SEL_IR : CAP_DR;
            CAP_DR: next_state = m ? EX1_DR : SH_DR;
            SH_DR:  next_state = m ? EX1_DR : SH_DR;
            EX1_DR: next_state = m ? UPD_DR : PAU_DR;
            PAU_DR: next_state = m ? EX2_DR : PAU_DR;
            EX2_DR: next_state = m ? UPD_DR : SH_DR;
            UPD_DR: next_state = m ? SEL_DR : RTI;
            SEL_IR: next_state = m ? TLR    : CAP_IR;
            CAP_IR: next_state = m ? EX1_IR : SH_IR;
            SH_IR:  next_state = m ? EX1_IR : SH_IR;
            EX1_IR: next_state = m ? UPD_IR : PAU_IR;
            PAU_IR: next_state = m ? EX2_IR : PAU_IR;
            EX2_IR: next_state = m ? UPD_IR : SH_IR;
            default: next_state = m ? SEL_DR : RTI;   // UPD_IR
        endcase
    endfunction

    integer seed, seed0, errors = 0, checks = 0;
    integer model = TLR;
    reg arc [0:31];
    integer arcs_hit, k;

    task chk(input cond, input [8*40-1:0] msg);
        begin
            checks = checks + 1;
            if (cond !== 1'b1) begin          // X counts as a failure
                errors = errors + 1;
                if (errors <= 20) $display("ERROR: %0s (t=%0t)", msg, $time);
            end
        end
    endtask

    // one TCK cycle: TMS/TDI set 10 ns after rise, TDO sampled 5 ns before next rise
    reg tdo_s;
    task clock(input reg m, input reg d);
        begin
            tms = m; tdi = d;
            #10 tck = 1'b0;
            #15 tdo_s = tdo;
            #5  tck = 1'b1;
            arc[model*2 + m] = 1'b1;
            model = next_state(model, m);
            #0;
            #1 chk(dut.u_tap.state == model[3:0], "TAP state differs from reference");
            #9;
        end
    endtask

    task reset_tms;
        integer i;
        begin
            for (i = 0; i < 5; i = i + 1) clock(1'b1, 1'b0);
            chk(model == TLR, "5 x TMS=1 did not reach Test-Logic-Reset");
            clock(1'b0, 1'b0);                     // -> Run-Test/Idle
        end
    endtask

    // from RTI: shift n bits through IR (ir=1) or DR (ir=0), end in RTI
    task shift(input reg ir, input [63:0] din, input integer n, output [63:0] dout);
        integer i;
        begin
            dout = 64'h0;
            clock(1'b1, 1'b0);                     // SEL_DR
            if (ir) clock(1'b1, 1'b0);             // SEL_IR
            clock(1'b0, 1'b0);                     // CAP
            clock(1'b0, 1'b0);                     // SHIFT (capture happened)
            for (i = 0; i < n; i = i + 1) begin
                clock(i == n - 1, din[i]);         // TDO sampled before this edge
                dout[i] = tdo_s;
            end
            clock(1'b1, 1'b0);                     // UPDATE
            clock(1'b0, 1'b0);                     // RTI
        end
    endtask

    reg [63:0] d, q;
    integer i, polls;
    reg [15:0] st;

    task run_mbist(output reg pass, output reg [7:0] errs);
        begin
            shift(1'b1, 64'h8, 4, q);              // IR = MBIST (1000)
            shift(1'b0, 64'h1, 16, q);             // start
            polls = 0;
            st = 16'h0;
            while (!st[1] && polls < 400) begin
                repeat (20) clock(1'b0, 1'b0);     // idle in RTI while BIST runs
                shift(1'b0, 64'h0, 16, q);
                st = q[15:0];
                polls = polls + 1;
            end
            chk(st[1], "MBIST never reported done");
            if (!st[1])
                $display("DEBUG tgl=%b sync=%b start=%b running=%b busy=%b done=%b status_clk=%h status_tck=%h ir=%h",
                         dut.u_tap.bist_start_tgl, dut.tgl_sync, dut.bist_start, dut.u_mbist.running,
                         dut.u_mbist.busy, dut.u_mbist.done, dut.status_clk, dut.status_tck, dut.u_tap.ir);
            pass = st[1] && !st[2];
            errs = st[15:8];
        end
    endtask

    reg pass;
    reg [7:0] errs;
    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 1;
        seed0 = seed;
        for (k = 0; k < 32; k = k + 1) arc[k] = 1'b0;
        tck = 1'b1;
        #1  trst_n = 1'b0;                     // real TRST_N pulse (an edge every simulator sees)
        #19 trst_n = 1'b1; rst = 1'b1;
        #40 rst = 1'b0;
        chk(dut.u_tap.state == TLR, "TRST_N did not reset the TAP");

        // ---- 1. random walk ----
        for (i = 0; i < 3000; i = i + 1) clock($random(seed) & 1, $random(seed) & 1);
        arcs_hit = 0;
        for (k = 0; k < 32; k = k + 1) arcs_hit = arcs_hit + arc[k];

        // ---- 2. reset from every state + IDCODE default ----
        for (k = 0; k < 16; k = k + 1) begin
            reset_tms;
            while (model != k) clock($random(seed) & 1, 1'b0);
            reset_tms;
        end
        shift(1'b0, 64'h0, 32, q);
        chk(q[31:0] == IDCODE, "IDCODE after reset is wrong");
        $display("IDCODE read = %h", q[31:0]);

        // ---- 3. IR capture, BYPASS, unused opcode ----
        shift(1'b1, 64'hF, 4, q);
        chk(q[3:0] == 4'b0101, "Capture-IR value is not 0101");
        for (k = 0; k < 2; k = k + 1) begin
            if (k == 1) shift(1'b1, 64'h6, 4, q);  // 0110 is unused -> BYPASS
            d = {$random(seed), $random(seed)};
            shift(1'b0, d, 64, q);
            chk(q[0] == 1'b0, "BYPASS did not capture 0");
            chk(q[63:1] == d[62:0], "BYPASS is not a 1-bit delay");
        end
        shift(1'b1, 64'h1, 4, q);                  // back to IDCODE
        shift(1'b0, 64'h0, 32, q);
        chk(q[31:0] == IDCODE, "IDCODE after IR load is wrong");

        // ---- 4. MBIST over JTAG ----
        run_mbist(pass, errs);
        chk(pass, "MBIST failed on a fault-free SRAM");
        $display("MBIST fault-free: pass=%0d errors=%0d", pass, errs);
        dut.u_sram.ftype  = 2;                      // SA1 at word 10, bit 3
        dut.u_sram.v_addr = 6'd10;
        dut.u_sram.v_bit  = 3;
        run_mbist(pass, errs);
        chk(!pass, "MBIST missed an injected stuck-at-1");
        $display("MBIST with SA1 @ word 10 bit 3: pass=%0d errors=%0d", pass, errs);
        dut.u_sram.ftype = 0;

        $display("TAP_RESULT seed=%0d checks=%0d errors=%0d arcs=%0d/32", seed0, checks, errors, arcs_hit);
        if (errors == 0 && arcs_hit == 32) $display("TEST PASSED");
        else                               $display("TEST FAILED");
        $finish;
    end
endmodule
