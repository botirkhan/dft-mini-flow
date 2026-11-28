// -----------------------------------------------------------------------------
// dft_cells.v -- tiny generic cell library for the scan-inserted gate netlist
// (one module per Yosys generic gate type, plus the mux-D scan flop).
// BUG_* macros inject cell-level defects for the mutation tests.
// -----------------------------------------------------------------------------
`timescale 1ns/1ps
module DFT_INV   (input A,       output Y); assign Y = ~A;          endmodule
module DFT_BUF   (input A,       output Y); assign Y = A;           endmodule
module DFT_AND2  (input A, B,    output Y); assign Y = A & B;       endmodule
module DFT_NAND2 (input A, B,    output Y); assign Y = ~(A & B);    endmodule
module DFT_OR2   (input A, B,    output Y); assign Y = A | B;       endmodule
module DFT_NOR2  (input A, B,    output Y); assign Y = ~(A | B);    endmodule
`ifdef BUG_XOR_AS_OR
module DFT_XOR2  (input A, B,    output Y); assign Y = A | B;       endmodule   // bug: wrong cell function
`else
module DFT_XOR2  (input A, B,    output Y); assign Y = A ^ B;       endmodule
`endif
module DFT_XNOR2 (input A, B,    output Y); assign Y = ~(A ^ B);    endmodule
module DFT_ANDNOT2 (input A, B,  output Y); assign Y = A & ~B;      endmodule
module DFT_ORNOT2  (input A, B,  output Y); assign Y = A | ~B;      endmodule
module DFT_MUX2  (input A, B, S, output Y); assign Y = S ? B : A;   endmodule

// mux-D scan flop: SE=1 shifts SI in, SE=0 captures D
module DFT_SDFF (input CK, D, SI, SE, output reg Q);
`ifdef BUG_SCAN_MUX_INV
    always @(posedge CK) Q <= SE ? D : SI;     // bug: scan-enable polarity inverted
`else
    always @(posedge CK) Q <= SE ? SI : D;
`endif
endmodule
