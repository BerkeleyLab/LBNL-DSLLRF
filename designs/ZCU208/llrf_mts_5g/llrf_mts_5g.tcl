# Block design of llrf_mts_5g: als_llrf_core_mts (als_llrf_mts with axil_llrf_core, 5 GS/s, 10x decimation and
# interpolation) with the waveform memories of mimo_mts_5g instead of the short ones, for pulses of 30 us: an
# axi_wave_cap per ADC stream (8192 x 32 bit) and an axil_wave_gen per DAC (8192 x 64 bit), the DAC's waveform plus the
# core's drive 0 or 1 chosen by the core's dac_src register (dac_drive_sel). The core is generated for 8 I/Q inputs.
# Built by patching the als_llrf_mts block design, as als_llrf_core_mts does; see README.md.
set here [file dirname [file normalize [info script]]]
set base_bd [file join $here .. als_llrf_mts als_llrf_mts.tcl]
set fd [open $base_bd r]
set bd_src [read $fd]
close $fd
set fd [open [file join $here procs.tcl] r]
set procs_src [read $fd]
close $fd

proc count_of { text pat } {
    set n 0
    set i 0
    while {[set i [string first $pat $text $i]] >= 0} {
        incr n
        incr i
    }
    return $n
}

set rx1_conn {connect_bd_intf_net -intf_net receiver_M01_AXIS [get_bd_intf_pins axil_llrf_0/s1_axis] [get_bd_intf_pins receiver/M01_AXIS]}
set rx_more $rx1_conn
for {set k 2} {$k < 16} {incr k} {
    append rx_more "\n  connect_bd_intf_net -intf_net receiver_M[format %02d $k]_AXIS \[get_bd_intf_pins axil_llrf_0/s${k}_axis\] \[get_bd_intf_pins receiver/M[format %02d $k]_AXIS\]"
}
set drv0_conn {connect_bd_intf_net -intf_net axil_llrf_0_m_axis [get_bd_intf_pins axil_llrf_0/m_axis] [get_bd_intf_pins transmitter/s1_axis]}
set edits [list \
    {set design_name als_llrf_mts} {set design_name llrf_mts_5g} \
    "\naxil_llrf\\\n" "\naxil_llrf_core\\\n" \
    "set block_name axil_llrf\n" "set block_name axil_llrf_core\n" \
    {-offset 0xA0240000 -range 0x00001000} {-offset 0xA0400000 -range 0x00200000} \
    $rx1_conn $rx_more \
    $drv0_conn "$drv0_conn\n  connect_bd_intf_net -intf_net axil_llrf_0_m1_axis \[get_bd_intf_pins axil_llrf_0/m1_axis\] \[get_bd_intf_pins transmitter/s2_axis\]\n  connect_bd_net -net axil_llrf_0_dac_src \[get_bd_pins axil_llrf_0/dac_src\] \[get_bd_pins transmitter/dac_src\]" \
    "   CONFIG.S_AXIS_SAMP_NUM {2} \\\n \] \$axil_llrf_0" "   CONFIG.S_AXIS_SAMP_NUM {2} \\\n   CONFIG.N_RX {8} \\\n \] \$axil_llrf_0" \
    "connect_bd_net -net axil_llrf_0_pulse_length " "connect_bd_net -net axil_llrf_0_capture_arm \[get_bd_pins axil_llrf_0/capture_arm\] \[get_bd_pins receiver/capture_arm\]\n  connect_bd_net -net axil_llrf_0_cw_apply \[get_bd_pins axil_llrf_0/cw_apply\] \[get_bd_pins transmitter/cw_apply\]\n  connect_bd_net -net axil_llrf_0_pulse_length " \
    "\ncreate_root_design \"\"" "\n$procs_src\ncreate_root_design \"\"" \
]
foreach {old new} $edits {
    set n [count_of $bd_src $old]
    if {$n != 1} {
        error "llrf_mts_5g.tcl: expected one '$old' in $base_bd, found $n"
    }
    set bd_src [string map [list $old $new] $bd_src]
}

# 5 GS/s with 10x decimation and interpolation (as als_llrf_core_mts). Pattern, replacement, expected matches.
set rate_edits {
    {CONFIG\.FREQ_HZ \{4000000000\}}                         {CONFIG.FREQ_HZ {5000000000}}  2
    {(CONFIG\.(ADC|DAC)[0-3]_Sampling_Rate) \{4\}}           {\1 {5}}                       8
    {(CONFIG\.(ADC|DAC)[0-3]_Refclk_Freq) \{4000\.000\}}     {\1 {5000.000}}                8
    {[ \t]*CONFIG\.(ADC|DAC)[0-3]_Outclk_Freq \{[0-9.]+\} \\\n} {}                          8
    {(CONFIG\.ADC_Decimation_Mode[0-3][0-3]) \{8\}}          {\1 {10}}                      16
    {(CONFIG\.DAC_Interpolation_Mode[0-3][0-3]) \{8\}}       {\1 {10}}                      8
}

# Address map: the memories replace the base's BRAM controllers. wave_cap n at 0xA0000000 + n * 128 KiB (16 of
# them), wave_gen n at 0xA0200000 + n * 256 KiB (8), the core at 0xA0400000 (2 MiB).
set assign_pre {assign_bd_address -offset }
set assign_post { -target_address_space [get_bd_addr_spaces zynq_ultra_ps_e_0/Data] [get_bd_addr_segs }
set new_assigns {}
set k 0
foreach c {m00 m01 m02 m03 m10 m11 m12 m13 m20 m21 m22 m23 m30 m31 m32 m33} {
    append new_assigns [format "  assign_bd_address -offset 0x%08X -range 0x00020000 -target_address_space \[get_bd_addr_spaces zynq_ultra_ps_e_0/Data\] \[get_bd_addr_segs receiver/$c/axi_wave_cap_0/s_axi/reg0\] -force\n" [expr {0xA0000000 + $k * 0x20000}]]
    incr k
}
for {set k 0} {$k < 8} {incr k} {
    append new_assigns [format "  assign_bd_address -offset 0x%08X -range 0x00040000 -target_address_space \[get_bd_addr_spaces zynq_ultra_ps_e_0/Data\] \[get_bd_addr_segs transmitter/dac$k/axil_wave_gen_0/s_axi/reg0\] -force\n" [expr {0xA0200000 + $k * 0x40000}]]
}
set n [regsub -all -- {[ \t]*assign_bd_address [^\n]*receiver/m[0-3][0-3]/axi_bram_ctrl_0[^\n]*\n} $bd_src {} bd_src]
if {$n != 16} { error "llrf_mts_5g.tcl: expected 16 receiver address lines, found $n" }
set n [regsub -all -- {[ \t]*assign_bd_address [^\n]*transmitter/hier_dac_cap/[^\n]*\n} $bd_src {} bd_src]
if {$n != 1} { error "llrf_mts_5g.tcl: expected 1 hier_dac_cap address line, found $n" }
set n [regsub -all -- {[ \t]*assign_bd_address [^\n]*transmitter/hier_dac_play/[^\n]*\n} $bd_src [string map {\\ \\\\ & \\&} $new_assigns] bd_src]
if {$n != 1} { error "llrf_mts_5g.tcl: expected 1 hier_dac_play address line, found $n" }

# the modules the base design checks for: its capture and playback modules are gone, the memories are here
set bs "\\\n"
set old_mod "axis_adder${bs}dac_streamer${bs}"
set new_mod "axi_wave_cap${bs}axil_wave_gen${bs}dac_drive_sel${bs}axis_idle_zero${bs}"
foreach {old new cnt} [list "adc_capture${bs}" "" 17 $old_mod $new_mod 1] {
    set n [count_of $bd_src $old]
    if {$n != $cnt} { error "llrf_mts_5g.tcl: expected $cnt '$old' in the module list, found $n" }
    set bd_src [string map [list $old $new] $bd_src]
}

foreach {re sub expected} $rate_edits {
    set n [regsub -all -- $re $bd_src $sub bd_src]
    if {$n != $expected} {
        error "llrf_mts_5g.tcl: expected $expected of '$re' in $base_bd, found $n"
    }
}
eval $bd_src
