// -----------------------------------------------------------------------------
// jtag_tap.sv -- IEEE 1149.1 TAP controller + instruction/data registers
//
//   16-state TAP FSM on TCK, async TRST_N, 4-bit IR (Capture-IR loads 4'b0101)
//   Instructions:  0001 IDCODE (default after reset)   32-bit IDCODE register
//                  1111 BYPASS (and every unused code)  1-bit bypass register
//                  1000 MBIST                           16-bit MBIST control/status
//   Shift registers move on the rising TCK edge, TDO changes on the falling
//   edge, IR/DR update on the falling edge in Update-IR / Update-DR.
//
//   MBIST DR: Capture loads {err_count[7:0], 5'b0, fail, done, busy}.
//             Update with bit 0 = 1 starts a March C- run (toggle to the clk domain).
// -----------------------------------------------------------------------------
module jtag_tap #(
    parameter logic [31:0] IDCODE = 32'h10DF_70A3    // made-up part number, bit 0 = 1
) (
    input  logic        tck,
    input  logic        trst_n,
    input  logic        tms,
    input  logic        tdi,
    output logic        tdo,
    output logic        tdo_en,
    // MBIST hooks (TCK domain)
    output logic        bist_start_tgl,      // toggles once per start request
    input  logic [15:0] bist_status          // already synchronized to TCK
);
    // TAP states (plain 4-bit codes; Icarus rejects ternaries on enum types)
    localparam logic [3:0]
        TLR    = 4'h0, RTI    = 4'h1,
        SEL_DR = 4'h2, CAP_DR = 4'h3, SH_DR  = 4'h4, EX1_DR = 4'h5,
        PAU_DR = 4'h6, EX2_DR = 4'h7, UPD_DR = 4'h8,
        SEL_IR = 4'h9, CAP_IR = 4'hA, SH_IR  = 4'hB, EX1_IR = 4'hC,
        PAU_IR = 4'hD, EX2_IR = 4'hE, UPD_IR = 4'hF;

    localparam logic [3:0] I_IDCODE = 4'b0001;
    /* verilator lint_off UNUSEDPARAM */
    localparam logic [3:0] I_BYPASS = 4'b1111;      // documents the opcode; decode treats any unused code as BYPASS
    /* verilator lint_on UNUSEDPARAM */
    localparam logic [3:0] I_MBIST  = 4'b1000;

    logic [3:0] state, nxt;

    always_comb begin
        case (state)
            TLR:    nxt = tms ? TLR    : RTI;
            RTI:    nxt = tms ? SEL_DR : RTI;
            SEL_DR: nxt = tms ? SEL_IR : CAP_DR;
            CAP_DR: nxt = tms ? EX1_DR : SH_DR;
            SH_DR:  nxt = tms ? EX1_DR : SH_DR;
            EX1_DR: nxt = tms ? UPD_DR : PAU_DR;
            PAU_DR: nxt = tms ? EX2_DR : PAU_DR;
            EX2_DR: nxt = tms ? UPD_DR : SH_DR;
`ifdef BUG_TAP_FSM
            UPD_DR: nxt = tms ? SEL_IR : RTI;     // bug: Update-DR + TMS=1 skips Select-DR
`else
            UPD_DR: nxt = tms ? SEL_DR : RTI;
`endif
            SEL_IR: nxt = tms ? TLR    : CAP_IR;
            CAP_IR: nxt = tms ? EX1_IR : SH_IR;
            SH_IR:  nxt = tms ? EX1_IR : SH_IR;
            EX1_IR: nxt = tms ? UPD_IR : PAU_IR;
            PAU_IR: nxt = tms ? EX2_IR : PAU_IR;
            EX2_IR: nxt = tms ? UPD_IR : SH_IR;
            UPD_IR: nxt = tms ? SEL_DR : RTI;
            default: nxt = TLR;
        endcase
    end

    always_ff @(posedge tck or negedge trst_n)
        if (!trst_n) state <= TLR;
        else         state <= nxt;

    // ---------------- instruction register ----------------
    logic [3:0] ir_sr, ir;
`ifdef BUG_TAP_IR_RESET
    localparam logic [3:0] IR_RESET = I_BYPASS;     // bug: reset instruction is BYPASS, not IDCODE
`else
    localparam logic [3:0] IR_RESET = I_IDCODE;
`endif

    always_ff @(posedge tck or negedge trst_n)
        if (!trst_n)              ir_sr <= 4'b0101;
        else if (state == CAP_IR) ir_sr <= 4'b0101;
        else if (state == SH_IR)  ir_sr <= {tdi, ir_sr[3:1]};

    always_ff @(negedge tck or negedge trst_n)
        if (!trst_n)              ir <= IR_RESET;
        else if (state == TLR)    ir <= IR_RESET;
        else if (state == UPD_IR) ir <= ir_sr;

    // ---------------- data registers ----------------
    logic        bypass_q;
    logic [31:0] id_sr;
    logic [15:0] bist_sr;

    wire sel_id    = (ir == I_IDCODE);
    wire sel_bist  = (ir == I_MBIST);               // anything else selects BYPASS

    always_ff @(posedge tck) begin
        if (state == CAP_DR) begin
            bypass_q <= 1'b0;
            if (sel_id)   id_sr   <= IDCODE;
            if (sel_bist) bist_sr <= bist_status;
        end else if (state == SH_DR) begin
            bypass_q <= tdi;
            if (sel_id)   id_sr   <= {tdi, id_sr[31:1]};
            if (sel_bist) bist_sr <= {tdi, bist_sr[15:1]};
        end
    end

    always_ff @(negedge tck or negedge trst_n)
        if (!trst_n)
            bist_start_tgl <= 1'b0;
        else if (state == UPD_DR && sel_bist && bist_sr[0])
            bist_start_tgl <= ~bist_start_tgl;

    // ---------------- TDO (falling edge) ----------------
    logic dr_out;
    always_comb begin
        if (sel_id)        dr_out = id_sr[0];
        else if (sel_bist) dr_out = bist_sr[0];
`ifdef BUG_BYPASS_COMB
        else               dr_out = tdi;            // bug: bypass is a wire, not a register
`else
        else               dr_out = bypass_q;
`endif
    end

    always_ff @(negedge tck or negedge trst_n)
        if (!trst_n) begin
            tdo <= 1'b0; tdo_en <= 1'b0;
        end else begin
            tdo_en <= (state == SH_DR) || (state == SH_IR);
            tdo    <= (state == SH_IR) ? ir_sr[0] : (state == SH_DR) ? dr_out : 1'b0;
        end
endmodule
