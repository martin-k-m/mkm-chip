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
select -assert-none {t:$dlatch}
synth -flatten -auto-top
check -assert
