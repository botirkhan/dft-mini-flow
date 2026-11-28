// -----------------------------------------------------------------------------
// coef_sram.sv -- behavioral 64x16 single-port coefficient SRAM with a
// built-in memory fault model (simulation only).
//
// The testbench picks one fault by writing ftype / v_addr / v_bit / a_addr /
// a_bit through hierarchical references (ftype = 0 means fault-free):
//   1 SA0 / 2 SA1        victim bit stuck at 0 / 1
//   3 TF_UP / 4 TF_DN    victim bit cannot make a 0->1 / 1->0 transition
//   5 CFIN_UP / 6 CFIN_DN    aggressor bit 0->1 / 1->0 inverts the victim bit
//   7 CFID_UP0 / 8 CFID_UP1  aggressor 0->1 forces victim to 0 / 1
//   9 CFID_DN0 / 10 CFID_DN1 aggressor 1->0 forces victim to 0 / 1
//   11 AF                accesses to address v_addr land on a_addr instead
// Read data is registered (1-cycle latency).
// -----------------------------------------------------------------------------
module coef_sram #(
    parameter int AW = 6,
    parameter int DW = 16
) (
    input  logic          clk,
    input  logic          en,
    input  logic          we,
    input  logic [AW-1:0] addr,
    input  logic [DW-1:0] wdata,
    output logic [DW-1:0] rdata
);
    logic [DW-1:0] mem [0:(1<<AW)-1];

    // fault configuration (set by the testbench)
    int            ftype = 0;
    logic [AW-1:0] v_addr = '0, a_addr = '0;
    int            v_bit = 0, a_bit = 0;

    function automatic logic [AW-1:0] decode(input logic [AW-1:0] a);
        return (ftype == 11 && a == v_addr) ? a_addr : a;
    endfunction

    function automatic logic [DW-1:0] sa_view(input logic [AW-1:0] a, input logic [DW-1:0] d);
        logic [DW-1:0] r;
        r = d;
        if (a == v_addr && ftype == 1) r[v_bit] = 1'b0;
        if (a == v_addr && ftype == 2) r[v_bit] = 1'b1;
        return r;
    endfunction

    // simulation model: blocking updates on module-level temporaries
    logic [AW-1:0] ea;
    logic [DW-1:0] old_w, new_w;
    logic          up, dn;

    always @(posedge clk) begin
        if (en) begin
            ea = decode(addr);
            if (we) begin
                old_w = mem[ea];
                new_w = wdata;
                if (ea == v_addr && ftype == 3 && old_w[v_bit] == 1'b0) new_w[v_bit] = 1'b0;
                if (ea == v_addr && ftype == 4 && old_w[v_bit] == 1'b1) new_w[v_bit] = 1'b1;
                new_w = sa_view(ea, new_w);
                mem[ea] = new_w;
                if (ea == a_addr && ftype >= 5 && ftype <= 10) begin
                    up = !old_w[a_bit] &&  new_w[a_bit];
                    dn =  old_w[a_bit] && !new_w[a_bit];
                    case (ftype)
                        5:  if (up) mem[v_addr][v_bit] = ~mem[v_addr][v_bit];
                        6:  if (dn) mem[v_addr][v_bit] = ~mem[v_addr][v_bit];
                        7:  if (up) mem[v_addr][v_bit] = 1'b0;
                        8:  if (up) mem[v_addr][v_bit] = 1'b1;
                        9:  if (dn) mem[v_addr][v_bit] = 1'b0;
                        10: if (dn) mem[v_addr][v_bit] = 1'b1;
                        default: ;
                    endcase
                end
            end else begin
                rdata <= sa_view(ea, mem[ea]);
            end
        end
    end
endmodule
