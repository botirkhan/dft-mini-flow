// -----------------------------------------------------------------------------
// dft_top.sv -- MAC + 64x16 coefficient SRAM + March C- MBIST + JTAG TAP
//
// The host owns the SRAM port in mission mode; while MBIST runs, the BIST
// controller owns it. A JTAG MBIST instruction starts a run and reads back
// {err_count, fail, done, busy}. TCK and CLK are asynchronous: the start
// request crosses as a toggle through a 2-flop synchronizer, and the status
// bits (quasi-static once the run is done) cross through 2-flop synchronizers.
// The MAC core itself is tested by full scan on its gate netlist (build/mac_scan.v).
// -----------------------------------------------------------------------------
module dft_top (
    input  logic        clk,
    input  logic        rst,
    // MAC stream
    input  logic        in_valid, in_first, in_last,
    input  logic [15:0] in_a, in_b,
    output logic        out_valid, out_last,
    output logic [39:0] acc_out,
    // coefficient SRAM host port
    input  logic        host_en, host_we,
    input  logic [5:0]  host_addr,
    input  logic [15:0] host_wdata,
    output logic [15:0] host_rdata,
    // JTAG
    input  logic        tck, trst_n, tms, tdi,
    output logic        tdo
);
    mac_pipe u_mac (
        .clk(clk), .rst(rst), .in_valid(in_valid), .in_first(in_first), .in_last(in_last),
        .in_a(in_a), .in_b(in_b), .out_valid(out_valid), .out_last(out_last), .acc_out(acc_out)
    );

    // ---------------- JTAG TAP ----------------
    logic        start_tgl, tdo_en;
    logic [15:0] status_tck;
    jtag_tap u_tap (
        .tck(tck), .trst_n(trst_n), .tms(tms), .tdi(tdi), .tdo(tdo), .tdo_en(tdo_en),
        .bist_start_tgl(start_tgl), .bist_status(status_tck)
    );

    // ---------------- TCK -> CLK: start toggle ----------------
    logic [2:0] tgl_sync;
    always_ff @(posedge clk)
        if (rst) tgl_sync <= '0;
        else     tgl_sync <= {tgl_sync[1:0], start_tgl};
    wire bist_start = tgl_sync[2] ^ tgl_sync[1];

    // ---------------- MBIST + SRAM ----------------
    logic       b_busy, b_done, b_fail, b_en, b_we;
    logic [7:0] b_err;
    logic [5:0] b_fail_addr, b_addr;
    logic [15:0] b_wdata, rdata;

    mbist_march #(.AW(6), .DW(16)) u_mbist (
        .clk(clk), .rst(rst), .start(bist_start),
        .busy(b_busy), .done(b_done), .fail(b_fail), .err_count(b_err), .fail_addr(b_fail_addr),
        .mem_en(b_en), .mem_we(b_we), .mem_addr(b_addr), .mem_wdata(b_wdata), .mem_rdata(rdata)
    );

    coef_sram #(.AW(6), .DW(16)) u_sram (
        .clk  (clk),
        .en   (b_busy ? b_en    : host_en),
        .we   (b_busy ? b_we    : host_we),
        .addr (b_busy ? b_addr  : host_addr),
        .wdata(b_busy ? b_wdata : host_wdata),
        .rdata(rdata)
    );
    assign host_rdata = rdata;

    // ---------------- CLK -> TCK: status ----------------
    logic [15:0] status_clk, s1, s2;
    assign status_clk = {b_err, 5'b0, b_fail, b_done, b_busy};
    always_ff @(posedge tck) begin
        s1 <= status_clk;
        s2 <= s1;
    end
    assign status_tck = s2;
endmodule
