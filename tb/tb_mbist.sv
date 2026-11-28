// -----------------------------------------------------------------------------
// tb_mbist.sv -- memory fault campaign for the March C- MBIST controller
//
// One fault at a time is injected into the 64x16 SRAM model, MBIST runs to
// completion and its fail flag is recorded. Fault classes:
//   SAF  every cell, SA0 and SA1                         (2048)
//   TF   every cell, up and down transitions             (2048)
//   CF   inversion + idempotent coupling, 6 kinds, random
//        aggressor/victim pairs in different words       (+INTER per kind)
//   CFW  the same 6 kinds inside one word (bit != bit)   (+INTRA per kind)
//   AF   address decoder: address v maps onto address a  (+AFN)
// A fault-free run must pass. Every injected fault must be detected.
// +SEED=<n> +INTER=<n> +INTRA=<n> +AFN=<n>
// -----------------------------------------------------------------------------
`timescale 1ns/1ps
module tb_mbist;
    reg clk = 1'b0, rst = 1'b1, start = 1'b0;
    wire busy, done, fail, en, we;
    wire [7:0] err_count;
    wire [5:0] fail_addr, addr;
    wire [15:0] wdata, rdata;

    mbist_march #(.AW(6), .DW(16)) u_bist (
        .clk(clk), .rst(rst), .start(start), .busy(busy), .done(done), .fail(fail),
        .err_count(err_count), .fail_addr(fail_addr),
        .mem_en(en), .mem_we(we), .mem_addr(addr), .mem_wdata(wdata), .mem_rdata(rdata)
    );
    coef_sram #(.AW(6), .DW(16)) u_sram (
        .clk(clk), .en(en), .we(we), .addr(addr), .wdata(wdata), .rdata(rdata)
    );

    always #5 clk = ~clk;

    integer seed, seed0, n_inter, n_intra, n_af;
    integer cycles, run_cycles;
    integer total [0:5], caught [0:5];       // 0 SAF 1 TF 2 CF 3 CFW 4 AF
    reg [8*4-1:0] cname [0:5];
    integer escapes = 0;

    task run_bist(output reg failed);
        begin
            @(negedge clk) start = 1'b1;
            @(negedge clk) start = 1'b0;
            cycles = 1;
            while (!done) begin
                @(negedge clk);
                cycles = cycles + 1;
            end
            failed = fail;
        end
    endtask

    task inject(input integer cls, input integer t, input integer va, input integer vb,
                input integer aa, input integer ab);
        reg failed;
        begin
            u_sram.ftype  = t;
            u_sram.v_addr = va; u_sram.v_bit = vb;
            u_sram.a_addr = aa; u_sram.a_bit = ab;
            run_bist(failed);
            total[cls] = total[cls] + 1;
            if (failed) caught[cls] = caught[cls] + 1;
            else begin
                escapes = escapes + 1;
                if (escapes <= 10)
                    $display("ESCAPE class %0s type %0d victim %0d.%0d aggressor %0d.%0d",
                             cname[cls], t, va, vb, aa, ab);
            end
            u_sram.ftype = 0;
        end
    endtask

    integer a, b, t, i, va, aa, vb, ab;
    reg failed, ff_fail;
    initial begin
        if (!$value$plusargs("SEED=%d", seed)) seed = 1;
        seed0 = seed;
        if (!$value$plusargs("INTER=%d", n_inter)) n_inter = 100;
        if (!$value$plusargs("INTRA=%d", n_intra)) n_intra = 50;
        if (!$value$plusargs("AFN=%d", n_af)) n_af = 200;
        cname[0] = "SAF"; cname[1] = "TF"; cname[2] = "CF"; cname[3] = "CFW"; cname[4] = "AF";
        for (i = 0; i < 6; i = i + 1) begin total[i] = 0; caught[i] = 0; end
        repeat (3) @(negedge clk);
        rst = 1'b0;

        // fault-free
        u_sram.ftype = 0;
        run_bist(failed);
        run_cycles = cycles;
        ff_fail = failed;
        $display("fault-free run: fail=%0d cycles=%0d", failed, run_cycles);

        for (a = 0; a < 64; a = a + 1)
            for (b = 0; b < 16; b = b + 1) begin
                inject(0, 1, a, b, 0, 0);       // SA0
                inject(0, 2, a, b, 0, 0);       // SA1
                inject(1, 3, a, b, 0, 0);       // TF up
                inject(1, 4, a, b, 0, 0);       // TF down
            end
        for (t = 5; t <= 10; t = t + 1) begin
            for (i = 0; i < n_inter; i = i + 1) begin
                va = $unsigned($random(seed)) % 64;
                aa = (va + 1 + $unsigned($random(seed)) % 63) % 64;   // different word
                inject(2, t, va, $unsigned($random(seed)) % 16, aa, $unsigned($random(seed)) % 16);
            end
            for (i = 0; i < n_intra; i = i + 1) begin
                va = $unsigned($random(seed)) % 64;
                vb = $unsigned($random(seed)) % 16;
                ab = (vb + 1 + $unsigned($random(seed)) % 15) % 16;   // different bit
                inject(3, t, va, vb, va, ab);
            end
        end
        for (i = 0; i < n_af; i = i + 1) begin
            va = $unsigned($random(seed)) % 64;
            aa = (va + 1 + $unsigned($random(seed)) % 63) % 64;
            inject(4, 11, va, 0, aa, 0);
        end

        for (i = 0; i < 5; i = i + 1)
            $display("MBIST_CLASS %0s injected=%0d detected=%0d", cname[i], total[i], caught[i]);
        $display("MBIST_RESULT seed=%0d cycles_per_run=%0d fault_free_fail=%0d injected=%0d escapes=%0d",
                 seed0, run_cycles, ff_fail,
                 total[0] + total[1] + total[2] + total[3] + total[4], escapes);
        if (escapes == 0 && ff_fail === 1'b0) $display("TEST PASSED");
        else              $display("TEST FAILED");
        $finish;
    end
endmodule
