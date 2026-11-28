// -----------------------------------------------------------------------------
// mbist_march.sv -- March C- memory BIST controller for a single-port SRAM
//
//   March C-:  {any(w0); up(r0,w1); up(r1,w0); down(r0,w1); down(r1,w0); any(r0)}
//   = 10N operations per data background. "0" is the background word D and
//   "1" is ~D. Five backgrounds (0000, 5555, 3333, 0F0F, 00FF) let it also see
//   coupling faults between bits of the same word. One operation per clock;
//   the SRAM has 1-cycle read latency, so each read is checked one cycle later.
// -----------------------------------------------------------------------------
module mbist_march #(
    parameter int AW = 6,
    parameter int DW = 16
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          start,          // 1-cycle pulse
    output logic          busy,
    output logic          done,           // sticky until next start
    output logic          fail,           // sticky until next start
    output logic [7:0]    err_count,      // saturating
    output logic [AW-1:0] fail_addr,      // first failing address
    // memory port
    output logic          mem_en,
    output logic          mem_we,
    output logic [AW-1:0] mem_addr,
    output logic [DW-1:0] mem_wdata,
    input  logic [DW-1:0] mem_rdata
);
    localparam logic [AW-1:0] LAST = {AW{1'b1}};   // highest address
`ifdef BUG_MBIST_ONE_BG
    localparam int NBG = 1;                       // bug: only the solid background
`else
    localparam int NBG = 5;
`endif

    function automatic logic [DW-1:0] background(input logic [2:0] i);
        logic [DW-1:0] p;
        for (int b = 0; b < DW; b++) begin
            case (i)
                3'd1: p[b] = b[0];                   // 0101...
                3'd2: p[b] = b[1];                   // 0011...
                3'd3: p[b] = b[2];                   // 00001111...
                3'd4: p[b] = b[3];                   // 0x00FF
                default: p[b] = 1'b0;
            endcase
        end
        background = p;
    endfunction

    // element e: number of ops, direction, and per-op (is_read, data_is_inverted)
    function automatic logic two_ops(input logic [2:0] e);
        two_ops = !(e == 3'd0 || e == 3'd5);
    endfunction
    function automatic logic is_down(input logic [2:0] e);
`ifdef BUG_MARCH_NO_DOWN
        is_down = 1'b0;                           // bug: descending elements run ascending
`else
        is_down = (e == 3'd3 || e == 3'd4);
`endif
    endfunction
    function automatic logic op_read(input logic [2:0] e, input logic o);
        op_read = (e != 3'd0) && !o;
    endfunction
    function automatic logic op_inv(input logic [2:0] e, input logic o);
        case (e)
            3'd0: op_inv = 1'b0;          // w0
            3'd1: op_inv = o;             // r0, w1
            3'd2: op_inv = !o;            // r1, w0
            3'd3: op_inv = o;             // r0, w1
            3'd4: op_inv = !o;            // r1, w0
            default: op_inv = 1'b0;       // r0
        endcase
    endfunction

    logic [2:0]    bg, elem;
    logic [AW-1:0] addr;
    logic          op;
    logic          running, draining;

    // read check pipeline
    logic          chk_v;
    logic [DW-1:0] chk_exp;
    logic [AW-1:0] chk_addr;

    logic [DW-1:0] cur_data;
    always_comb begin
        cur_data = background(bg);
        if (op_inv(elem, op)) cur_data = ~cur_data;
    end

    assign mem_en    = running;
    assign mem_we    = running && !op_read(elem, op);
    assign mem_addr  = addr;
    assign mem_wdata = cur_data;
    assign busy      = running || draining;

    logic [DW-1:0] cmp_mask;
`ifdef BUG_MBIST_CMP_MASK
    assign cmp_mask = {1'b0, {(DW-1){1'b1}}};     // bug: MSB never compared
`else
    assign cmp_mask = '1;
`endif
    wire mismatch = chk_v && (((mem_rdata ^ chk_exp) & cmp_mask) != '0);

    always_ff @(posedge clk) begin
        if (rst) begin
            running <= 1'b0; draining <= 1'b0; done <= 1'b0; fail <= 1'b0;
            err_count <= '0; fail_addr <= '0; chk_v <= 1'b0;
            bg <= '0; elem <= '0; addr <= '0; op <= 1'b0;
        end else begin
            // check the read issued last cycle
            if (mismatch) begin
                if (!fail) fail_addr <= chk_addr;
                fail <= 1'b1;
                if (err_count != 8'hFF) err_count <= err_count + 8'd1;
            end
            chk_v    <= running && op_read(elem, op);
            chk_exp  <= cur_data;
            chk_addr <= addr;
            draining <= 1'b0;

            if (start && !running) begin
                running <= 1'b1; done <= 1'b0; fail <= 1'b0; err_count <= '0;
                bg <= '0; elem <= '0; op <= 1'b0; addr <= '0;
            end else if (running) begin
                if (!op && two_ops(elem)) begin
                    op <= 1'b1;
                end else begin
                    op <= 1'b0;
                    if (( is_down(elem) && addr == '0) ||
                        (!is_down(elem) && addr == LAST)) begin
                        // element finished
                        if (elem == 3'd5) begin
                            elem <= '0;
                            if (bg == 3'(NBG - 1)) begin
                                running <= 1'b0; draining <= 1'b1;
                            end else begin
                                bg <= bg + 3'd1;
                            end
                            addr <= '0;
                        end else begin
                            elem <= elem + 3'd1;
                            addr <= is_down(elem + 3'd1) ? LAST : '0;
                        end
                    end else begin
                        addr <= is_down(elem) ? addr - 1'b1 : addr + 1'b1;
                    end
                end
            end
            if (draining) done <= 1'b1;
        end
    end
endmodule
