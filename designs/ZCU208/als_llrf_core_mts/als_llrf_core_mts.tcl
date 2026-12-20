# Block design of als_llrf_core_mts: the block design of als_llrf_mts in the directory beside the one this script is
# sourced from (a symlink to it in LBL208/ takes LBL208/als_llrf_mts), with its LLRF
# block, axil_llrf, replaced by axil_llrf_core (llrf_core_ip from uspas_llrf, plan step 19e). The ports and
# connections are the same; the register window grows from 4 KiB to 2 MiB, so it moves to a 2 MiB boundary. The data
# converters run at 5 GS/s (10x decimation and interpolation) instead of 4 GS/s (8x).
set base_bd [file join [file dirname [file normalize [info script]]] .. als_llrf_mts als_llrf_mts.tcl]
set fd [open $base_bd r]
set bd_src [read $fd]
close $fd

set edits {
    {set design_name als_llrf_mts}
    {set design_name als_llrf_core_mts}
    "\naxil_llrf\\\n"
    "\naxil_llrf_core\\\n"
    "set block_name axil_llrf\n"
    "set block_name axil_llrf_core\n"
    {-offset 0xA0240000 -range 0x00001000}
    {-offset 0xA0400000 -range 0x00200000}
}
foreach {old new} $edits {
    set n 0
    set i 0
    while {[set i [string first $old $bd_src $i]] >= 0} {
        incr n
        incr i
    }
    if {$n != 1} {
        error "als_llrf_core_mts.tcl: expected one '$old' in $base_bd, found $n"
    }
    set bd_src [string map [list $old $new] $bd_src]
}

# The converters run at 5 GS/s instead of 4 GS/s, with 10x decimation and interpolation instead of 8x, so the
# fabric side stays at 500 MS/s IQ (the LLRF block sees the same streams). The tile output clocks (unconnected) are
# left to the IP's defaults for the new rate. Each pattern: regexp, replacement, expected number of matches.
set rate_edits {
    {CONFIG\.FREQ_HZ \{4000000000\}}                         {CONFIG.FREQ_HZ {5000000000}}  2
    {(CONFIG\.(ADC|DAC)[0-3]_Sampling_Rate) \{4\}}           {\1 {5}}                       8
    {(CONFIG\.(ADC|DAC)[0-3]_Refclk_Freq) \{4000\.000\}}     {\1 {5000.000}}                8
    {[ \t]*CONFIG\.(ADC|DAC)[0-3]_Outclk_Freq \{[0-9.]+\} \\\n} {}                          8
    {(CONFIG\.ADC_Decimation_Mode[0-3][0-3]) \{8\}}          {\1 {10}}                      16
    {(CONFIG\.DAC_Interpolation_Mode[0-3][0-3]) \{8\}}       {\1 {10}}                      8
}
foreach {re sub expected} $rate_edits {
    set n [regsub -all -- $re $bd_src $sub bd_src]
    if {$n != $expected} {
        error "als_llrf_core_mts.tcl: expected $expected of '$re' in $base_bd, found $n"
    }
}
eval $bd_src
