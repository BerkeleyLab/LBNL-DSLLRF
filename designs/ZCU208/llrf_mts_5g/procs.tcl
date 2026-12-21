# Hierarchies of llrf_mts_5g that replace the ones of als_llrf_mts: the receiver's channels (axi_wave_cap instead of
# adc_capture + BRAM) and the transmitter (one axil_wave_gen + dac_drive_sel per DAC). Sourced by llrf_mts_5g.tcl
# after the procs of als_llrf_mts, so these definitions win.

proc llrf_hier_begin { parentCell nameHier } {
  set parentObj [get_bd_cells $parentCell]
  if { $parentObj eq "" } {
    error "Unable to find parent cell <$parentCell>"
  }
  set old [current_bd_instance .]
  current_bd_instance $parentObj
  set hier_obj [create_bd_cell -type hier $nameHier]
  current_bd_instance $hier_obj
  return $old
}

proc llrf_module { block cell } {
  return [create_bd_cell -type module -reference $block $cell]
}

# One ADC I or Q stream: 16 bit at 500 MHz -> 32 bit (2 samples) at 250 MHz, to the LLRF core (M00_AXIS) and to a
# waveform capture memory of 8192 x 32 bit (16K samples, 33 us at 500 MS/s).
proc create_hier_cell_rxch { parentCell nameHier } {
  set old [llrf_hier_begin $parentCell $nameHier]

  create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:axis_rtl:1.0 M00_AXIS
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 S_AXIS
  create_bd_pin -dir I -type clk aclk
  create_bd_pin -dir I -type clk axis_clk
  create_bd_pin -dir I capture_arm
  create_bd_pin -dir I -from 15 -to 0 pulse_length
  create_bd_pin -dir I -type rst s_axi_aresetn
  create_bd_pin -dir I trig_cap
  create_bd_pin -dir O -type intr write_done_0

  set cap [llrf_module axi_wave_cap axi_wave_cap_0]
  set_property -dict [list CONFIG.AXI_DATA_WIDTH {32} CONFIG.ROW_WIDTH {32} CONFIG.GRANULE {32} CONFIG.DEPTH {8192}] $cap

  set bc [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_broadcaster:1.1 axis_broadcaster_0]
  set cc [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_clock_converter:1.1 axis_clock_converter_0]
  set_property -dict [list CONFIG.ACLK_RATIO {1:2} CONFIG.IS_ACLK_ASYNC {1}] $cc
  set dw [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_dwidth_converter:1.1 axis_dwidth_converter_0]
  set_property -dict [list CONFIG.M_TDATA_NUM_BYTES {4}] $dw
  set rs [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_register_slice:1.1 axis_register_slice_0]
  set_property -dict [list CONFIG.REG_CONFIG {8}] $rs

  connect_bd_intf_net [get_bd_intf_pins S_AXIS] [get_bd_intf_pins $dw/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $dw/M_AXIS] [get_bd_intf_pins $cc/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $cc/M_AXIS] [get_bd_intf_pins $bc/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $bc/M00_AXIS] [get_bd_intf_pins M00_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $bc/M01_AXIS] [get_bd_intf_pins $rs/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $rs/M_AXIS] [get_bd_intf_pins $cap/s_axis]
  connect_bd_intf_net [get_bd_intf_pins S_AXI] [get_bd_intf_pins $cap/s_axi]

  connect_bd_net [get_bd_pins aclk] [get_bd_pins $cc/s_axis_aclk] [get_bd_pins $dw/aclk]
  connect_bd_net [get_bd_pins axis_clk] [get_bd_pins $cc/m_axis_aclk] [get_bd_pins $bc/aclk] [get_bd_pins $rs/aclk] [get_bd_pins $cap/axis_clk]
  connect_bd_net [get_bd_pins s_axi_aresetn] [get_bd_pins $cc/s_axis_aresetn] [get_bd_pins $cc/m_axis_aresetn] [get_bd_pins $dw/aresetn] [get_bd_pins $bc/aresetn] [get_bd_pins $rs/aresetn] [get_bd_pins $cap/axis_aresetn]
  connect_bd_net [get_bd_pins pulse_length] [get_bd_pins $cap/n_rows]
  connect_bd_net [get_bd_pins trig_cap] [get_bd_pins $cap/trigger]
  connect_bd_net [get_bd_pins $cap/write_done] [get_bd_pins write_done_0]
  connect_bd_net [get_bd_pins capture_arm] [get_bd_pins $cap/arm_all]

  current_bd_instance $old
}

foreach ch {m00 m01 m02 m03 m10 m11 m12 m13 m20 m21 m22 m23 m30 m31 m32 m33} {
  proc create_hier_cell_$ch { parentCell nameHier } { create_hier_cell_rxch $parentCell $nameHier }
}

# One DAC: waveform memory (axil_wave_gen, 64 bit x 8192 at 250 MHz) + the core's drive (dac_drive_sel), then
# 250 MHz 64 bit -> 500 MHz 32 bit (one I/Q sample per clock) for the RFDC.
proc create_hier_cell_txdac { parentCell nameHier } {
  set old [llrf_hier_begin $parentCell $nameHier]

  create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:axis_rtl:1.0 M_AXIS_0
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 s_drv0_axis
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 s_drv1_axis
  create_bd_pin -dir I -type clk aclk
  create_bd_pin -dir I -type clk axis_clk
  create_bd_pin -dir I cw_apply
  create_bd_pin -dir I enable
  create_bd_pin -dir I -type rst s_axi_aresetn
  create_bd_pin -dir I -from 1 -to 0 src
  create_bd_pin -dir I trigger

  set wg [llrf_module axil_wave_gen axil_wave_gen_0]
  set_property -dict [list CONFIG.C_S_AXI_DATA_WIDTH {64} CONFIG.OUT_DATA_WIDTH {64} CONFIG.GRANULE {64} \
    CONFIG.BANK_DEPTH {8192} CONFIG.HAS_ENABLE {1}] $wg
  set_property -dict [list CONFIG.FREQ_HZ {250000000}] [get_bd_intf_pins $wg/m_axis]
  set sel [llrf_module dac_drive_sel dac_drive_sel_0]
  set_property -dict [list CONFIG.SAMP_DW {16} CONFIG.SAMP_NUM {4}] $sel
  set cc [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_clock_converter:1.1 axis_clock_converter_0]
  set_property -dict [list CONFIG.IS_ACLK_ASYNC {1}] $cc
  set dw [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_dwidth_converter:1.1 axis_dwidth_converter_0]
  set_property -dict [list CONFIG.M_TDATA_NUM_BYTES {4}] $dw
  set rs [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_register_slice:1.1 axis_register_slice_0]
  set_property -dict [list CONFIG.REG_CONFIG {8}] $rs
  set iz [llrf_module axis_idle_zero axis_idle_zero_0]
  set_property -dict [list CONFIG.DATA_WIDTH {32}] $iz

  connect_bd_intf_net [get_bd_intf_pins S_AXI] [get_bd_intf_pins $wg/s_axi]
  connect_bd_intf_net [get_bd_intf_pins $wg/m_axis] [get_bd_intf_pins $sel/s_wave_axis]
  connect_bd_intf_net [get_bd_intf_pins s_drv0_axis] [get_bd_intf_pins $sel/s_drv0_axis]
  connect_bd_intf_net [get_bd_intf_pins s_drv1_axis] [get_bd_intf_pins $sel/s_drv1_axis]
  connect_bd_intf_net [get_bd_intf_pins $sel/m_axis] [get_bd_intf_pins $cc/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $cc/M_AXIS] [get_bd_intf_pins $dw/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $dw/M_AXIS] [get_bd_intf_pins $rs/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins $rs/M_AXIS] [get_bd_intf_pins $iz/s_axis]
  connect_bd_intf_net [get_bd_intf_pins $iz/m_axis] [get_bd_intf_pins M_AXIS_0]

  connect_bd_net [get_bd_pins axis_clk] [get_bd_pins $wg/s_axi_aclk] [get_bd_pins $sel/axis_aclk] [get_bd_pins $cc/s_axis_aclk]
  connect_bd_net [get_bd_pins aclk] [get_bd_pins $cc/m_axis_aclk] [get_bd_pins $dw/aclk] [get_bd_pins $rs/aclk] [get_bd_pins $iz/aclk]
  connect_bd_net [get_bd_pins s_axi_aresetn] [get_bd_pins $wg/s_axi_aresetn] [get_bd_pins $sel/axis_aresetn] [get_bd_pins $cc/s_axis_aresetn] [get_bd_pins $cc/m_axis_aresetn] [get_bd_pins $dw/aresetn] [get_bd_pins $rs/aresetn] [get_bd_pins $iz/aresetn]
  connect_bd_net [get_bd_pins enable] [get_bd_pins $wg/enable]
  connect_bd_net [get_bd_pins trigger] [get_bd_pins $wg/trigger]
  connect_bd_net [get_bd_pins src] [get_bd_pins $sel/src]
  connect_bd_net [get_bd_pins cw_apply] [get_bd_pins $wg/cw_apply]

  current_bd_instance $old
}

proc create_hier_cell_transmitter { parentCell nameHier } {
  set old [llrf_hier_begin $parentCell $nameHier]

  for {set i 0} {$i < 8} {incr i} {
    create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:axis_rtl:1.0 M0${i}_AXIS
  }
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:aximm_rtl:1.0 S_AXI
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 s1_axis
  create_bd_intf_pin -mode Slave -vlnv xilinx.com:interface:axis_rtl:1.0 s2_axis
  create_bd_pin -dir I S_AXI_CLK
  create_bd_pin -dir I S_AXI_RESETN
  create_bd_pin -dir I aclk
  create_bd_pin -dir I cw_apply
  create_bd_pin -dir I enable
  create_bd_pin -dir I -from 15 -to 0 pulse_length
  create_bd_pin -dir I trig_cap
  create_bd_pin -dir I -from 15 -to 0 dac_src

  # the core's drive 0 (s1_axis, with tready) and drive 1 (s2_axis, free-running) to every DAC
  set bc0 [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_broadcaster:1.1 bc_drive0]
  set bc1 [create_bd_cell -type ip -vlnv xilinx.com:ip:axis_broadcaster:1.1 bc_drive1]
  foreach {bc ready} [list $bc0 1 $bc1 0] {
    set cfg [list CONFIG.NUM_MI {8} CONFIG.HAS_TREADY $ready CONFIG.S_TDATA_NUM_BYTES {8} CONFIG.M_TDATA_NUM_BYTES {8}]
    for {set i 0} {$i < 8} {incr i} {
      lappend cfg CONFIG.M0${i}_TDATA_REMAP {tdata[63:0]}
    }
    set_property -dict $cfg $bc
  }
  set ic [create_bd_cell -type ip -vlnv xilinx.com:ip:axi_interconnect:2.1 interconnect]
  set cfg [list CONFIG.ENABLE_ADVANCED_OPTIONS {0} CONFIG.NUM_MI {8} CONFIG.S00_HAS_DATA_FIFO {2} \
    CONFIG.S00_HAS_REGSLICE {3} CONFIG.STRATEGY {2}]
  for {set i 0} {$i < 8} {incr i} {
    lappend cfg CONFIG.M0${i}_HAS_DATA_FIFO {0} CONFIG.M0${i}_HAS_REGSLICE {3}
  }
  set_property -dict $cfg $ic

  connect_bd_intf_net [get_bd_intf_pins S_AXI] [get_bd_intf_pins $ic/S00_AXI]
  connect_bd_intf_net [get_bd_intf_pins s1_axis] [get_bd_intf_pins $bc0/S_AXIS]
  connect_bd_intf_net [get_bd_intf_pins s2_axis] [get_bd_intf_pins $bc1/S_AXIS]
  connect_bd_net [get_bd_pins S_AXI_CLK] [get_bd_pins $bc0/aclk] [get_bd_pins $bc1/aclk] [get_bd_pins $ic/ACLK] [get_bd_pins $ic/S00_ACLK]
  connect_bd_net [get_bd_pins S_AXI_RESETN] [get_bd_pins $bc0/aresetn] [get_bd_pins $bc1/aresetn] [get_bd_pins $ic/ARESETN] [get_bd_pins $ic/S00_ARESETN]

  for {set i 0} {$i < 8} {incr i} {
    create_hier_cell_txdac [current_bd_instance .] dac$i
    set sl [create_bd_cell -type ip -vlnv xilinx.com:ip:xlslice:1.0 src_slice$i]
    set_property -dict [list CONFIG.DIN_WIDTH {16} CONFIG.DIN_FROM [expr {2*$i+1}] CONFIG.DIN_TO [expr {2*$i}] CONFIG.DOUT_WIDTH {2}] $sl
    connect_bd_net [get_bd_pins dac_src] [get_bd_pins $sl/Din]
    connect_bd_net [get_bd_pins $sl/Dout] [get_bd_pins dac$i/src]
    connect_bd_intf_net [get_bd_intf_pins dac$i/M_AXIS_0] [get_bd_intf_pins M0${i}_AXIS]
    connect_bd_intf_net [get_bd_intf_pins $ic/M0${i}_AXI] [get_bd_intf_pins dac$i/S_AXI]
    connect_bd_intf_net [get_bd_intf_pins $bc0/M0${i}_AXIS] [get_bd_intf_pins dac$i/s_drv0_axis]
    connect_bd_intf_net [get_bd_intf_pins $bc1/M0${i}_AXIS] [get_bd_intf_pins dac$i/s_drv1_axis]
    connect_bd_net [get_bd_pins S_AXI_CLK] [get_bd_pins dac$i/axis_clk] [get_bd_pins $ic/M0${i}_ACLK]
    connect_bd_net [get_bd_pins S_AXI_RESETN] [get_bd_pins dac$i/s_axi_aresetn] [get_bd_pins $ic/M0${i}_ARESETN]
    connect_bd_net [get_bd_pins aclk] [get_bd_pins dac$i/aclk]
    connect_bd_net [get_bd_pins cw_apply] [get_bd_pins dac$i/cw_apply]
    connect_bd_net [get_bd_pins enable] [get_bd_pins dac$i/enable]
    connect_bd_net [get_bd_pins trig_cap] [get_bd_pins dac$i/trigger]
  }
  connect_bd_net -net pulse_length_1 -boundary_type lower [get_bd_pins pulse_length]

  current_bd_instance $old
}

# The receiver of als_llrf_mts passes channels m00 and m01 to the LLRF block; this one passes all 16 (M00_AXIS to
# M15_AXIS, in the order m00 m01 m02 m03 m10 ... m33) to the core's 8 I/Q inputs.
rename create_hier_cell_receiver create_hier_cell_receiver_base
proc create_hier_cell_receiver { parentCell nameHier } {
  create_hier_cell_receiver_base $parentCell $nameHier
  set old [current_bd_instance .]
  current_bd_instance [get_bd_cells /$nameHier]
  set chans {m00 m01 m02 m03 m10 m11 m12 m13 m20 m21 m22 m23 m30 m31 m32 m33}
  create_bd_pin -dir I capture_arm
  foreach c $chans {
    connect_bd_net [get_bd_pins capture_arm] [get_bd_pins $c/capture_arm]
  }
  for {set k 2} {$k < 16} {incr k} {
    set pin [format "M%02d_AXIS" $k]
    create_bd_intf_pin -mode Master -vlnv xilinx.com:interface:axis_rtl:1.0 $pin
    connect_bd_intf_net [get_bd_intf_pins [lindex $chans $k]/M00_AXIS] [get_bd_intf_pins $pin]
  }
  current_bd_instance $old
}
