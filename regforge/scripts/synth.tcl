# Run from the output folder: yosys -c synth.tcl
# Fails on a latch or a wiring problem. This is generic gates, not a real chip library.
yosys -import
set list [open rtl.f]
foreach line [split [read $list] "\n"] {
    if {$line ne "" && ![string match "//*" $line]} { read_verilog -sv $line }
}
close $list
hierarchy -check -auto-top
procs ;# yosys "proc" is called "procs" here, because Tcl already has a proc
# Every latch cell type by name: $sr, $dlatch, $adlatch, $dlatchsr and the gates.
# Not a pattern such as *latch*: module and parameter names are part of cell types.
# Checked again after synth, because some only turn into a latch there.
set latches {t:$sr t:$dlatch t:$adlatch t:$dlatchsr t:$_SR_* t:$_*LATCH*}
select -assert-none {*}$latches
synth -flatten -auto-top
select -assert-none {*}$latches
check -assert
tee -q -o synth.stat stat
