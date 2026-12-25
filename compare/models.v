// Simulation models for scripts/compare-tools.py, of cells that the tools'
// own library (cells_sim.v) only declares. model_<cell> stands for <cell>.

`timescale 1ns / 1ps

// iCE40 UltraPlus's RGB LED driver: pulls a pad low while its PWM is 1.
module model_SB_RGBA_DRV (
    input CURREN, RGBLEDEN, RGB0PWM, RGB1PWM, RGB2PWM,
    output RGB0, RGB1, RGB2
);
  parameter CURRENT_MODE = "0b0";
  parameter RGB0_CURRENT = "0b000000";
  parameter RGB1_CURRENT = "0b000000";
  parameter RGB2_CURRENT = "0b000000";
  wire on = CURREN && RGBLEDEN;
  assign RGB0 = !(on && RGB0PWM);
  assign RGB1 = !(on && RGB1PWM);
  assign RGB2 = !(on && RGB2PWM);
endmodule
