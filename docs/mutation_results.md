# Mutation results

8/8 injected bugs caught (xsim).

| Macro | Breaks | Caught by | Result |
|---|---|---|---|
| `BUG_SCAN_MUX_INV` | scan flop shifts when it should capture (SE polarity) | tb_scan | caught |
| `BUG_XOR_AS_OR` | XOR cell behaves as OR in the gate netlist | tb_equiv | caught |
| `BUG_TAP_FSM` | Update-DR + TMS=1 goes to Select-IR | tb_tap | caught |
| `BUG_TAP_IR_RESET` | reset instruction is BYPASS instead of IDCODE | tb_tap | caught |
| `BUG_BYPASS_COMB` | BYPASS is a wire, not a 1-bit register | tb_tap | caught |
| `BUG_MARCH_NO_DOWN` | March C- descending elements run ascending | tb_mbist | caught |
| `BUG_MBIST_CMP_MASK` | MBIST comparator ignores bit 15 | tb_mbist | caught |
| `BUG_MBIST_ONE_BG` | only the solid data background is used | tb_mbist | caught |
