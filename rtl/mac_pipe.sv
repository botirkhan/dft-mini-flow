// -----------------------------------------------------------------------------
// mac_pipe.sv -- 3-stage pipelined signed multiply-accumulate (MAC) unit
// (same RTL as github.com/botirkhan/mac-asic-sky130, mutation hooks removed)
//
//   Stage 1: register operands a, b and the control bits
//   Stage 2: register the full-precision product a*b
//   Stage 3: accumulate: acc <= first ? p : acc + p
//
// in_first restarts the accumulator, in_last marks the final sample and
// out_last flags the finished dot product. Datapath registers have no reset
// and are clock-enabled by the valid pipeline; only valid bits are reset.
// This is the core that the DFT flow synthesizes, scan-inserts and runs ATPG on.
// -----------------------------------------------------------------------------
module mac_pipe #(
    parameter int DW    = 16,
    parameter int GUARD = 8,
    parameter int AW    = 2*DW + GUARD
) (
    input  logic                 clk,
    input  logic                 rst,        // synchronous, active high
    input  logic                 in_valid,
    input  logic                 in_first,
    input  logic                 in_last,
    input  logic signed [DW-1:0] in_a,
    input  logic signed [DW-1:0] in_b,
    output logic                 out_valid,
    output logic                 out_last,
    output logic signed [AW-1:0] acc_out
);
    localparam int PW = 2*DW;

    logic v1, v2, v3;
    logic f1, f2;
    logic l1, l2, l3;

    always_ff @(posedge clk) begin
        if (rst) begin
            v1 <= 1'b0;  v2 <= 1'b0;  v3 <= 1'b0;
        end else begin
            v1 <= in_valid;
            v2 <= v1;
            v3 <= v2;
        end
    end

    always_ff @(posedge clk) begin
        if (in_valid) begin f1 <= in_first; l1 <= in_last; end
        if (v1)       begin f2 <= f1;       l2 <= l1;      end
        if (v2)       begin                 l3 <= l2;      end
    end

    logic signed [DW-1:0] a1, b1;
    logic signed [PW-1:0] p2;
    logic signed [AW-1:0] acc3;

    always_ff @(posedge clk) begin
        if (in_valid) begin
            a1 <= in_a;
            b1 <= in_b;
        end
    end

    always_ff @(posedge clk) begin
        if (v1)
            p2 <= a1 * b1;
    end

    logic signed [AW-1:0] p2_ext;
    assign p2_ext = {{(AW-PW){p2[PW-1]}}, p2};

    always_ff @(posedge clk) begin
        if (v2)
            acc3 <= f2 ? p2_ext : (acc3 + p2_ext);
    end

    assign out_valid = v3;
    assign out_last  = v3 & l3;
    assign acc_out   = acc3;
endmodule
