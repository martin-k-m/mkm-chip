# The whole flow for one register map: generate, lint, simulate, synthesise.
# Stops at the first step that fails and says which one. `make` runs it as
#   MAP=maps/timer.toml BUS=apb yosys -Q -T -c scripts/flow.tcl
# It is plain Tcl and uses no yosys command, so `tclsh scripts/flow.tcl` works too.
#
# Read from the environment:
#   MAP     register map (timer)           BUS     simple (default) or apb
#   OUT     output folder                  STRICT  1: a tool that is missing is a failure
#   VERILATOR  name of the verilator program

proc setting {name default} {
    if {[info exists ::env($name)] && $::env($name) ne ""} { return $::env($name) }
    return $default
}

proc say {text} { puts $text; flush stdout }

# Run one program. Returns what it printed; raises an error if it exits non-zero.
# 2>@1 sends its error output to the same place, so nothing it says is lost.
proc run {args} { return [exec {*}$args 2>@1] }

# Like run, but any output is a failure. For tools that only speak to complain.
proc run_silent {args} {
    set text [run {*}$args]
    if {$text ne ""} { error $text }
}

# Run one named step. On any error: say which step, and stop everything.
set number 0
proc step {name body} {
    incr ::number
    say "== step $::number of 4: $name"
    if {[catch {uplevel #0 $body} message]} {
        say [regsub {\nchild process exited abnormally$} $message ""]
        say "flow: STOPPED at step $::number ($name). Later steps did not run."
        exit 1
    }
}

set root [file dirname [file dirname [file normalize [info script]]]]
set map  [file normalize [setting MAP $root/maps/timer.toml]]
set bus  [setting BUS simple]
set base [file rootname [file tail $map]]
if {$bus ne "simple"} { append base _$bus }
set out  [file normalize [setting OUT $root/build/$base]]
set verilator [setting VERILATOR verilator]
set skipped {}

step generate {
    set ::env(PYTHONPATH) $root
    say [run python3 -m regforge $map -o $out --bus $bus]
    cd $out
    # rtl.f names the register block first. The C header is named after it.
    set list [open rtl.f]
    foreach line [split [read $list] "\n"] {
        if {$line ne "" && ![string match "//*" $line]} { lappend sources $line }
    }
    close $list
    set header include/[file rootname [file tail [lindex $sources 0]]].h
}

step lint {
    run_silent iverilog -g2012 -Wall -o sim.vvp -f sim.f
    say "iverilog: no warnings"
    if {[auto_execok $verilator] ne ""} {
        run $verilator --lint-only -Wall -f rtl.f
        say "verilator: no warnings"
    } elseif {[setting STRICT 0]} {
        error "$verilator is not installed, and STRICT=1 allows no skipped tool"
    } else {
        lappend skipped verilator
        say "verilator: NOT INSTALLED, this lint was SKIPPED"
    }
    run_silent cc -std=c11 -Wall -Wextra -Werror -fsyntax-only -x c $header
    say "C header: compiles"
}

step simulate {
    set log [run vvp sim.vvp]
    if {![regexp -line {^PASS.*} $log passed]} { error "$log\nno PASS line" }
    say $passed
}

step synthesise {
    # A second yosys: an error inside yosys ends the process, and this script
    # must survive it to report the step.
    run yosys -q -l synth.log -c $root/scripts/synth.tcl
    set log [open synth.stat]
    foreach line [split [read $log] "\n"] {
        # Yosys 0.52 and older print "Number of cells: 202", newer ones "202 cells".
        if {[regexp {Number of cells|\d+ cells$|_[A-Z]*DFF} $line]} { say $line }
    }
    close $log
}

if {[llength $skipped]} {
    say "flow: NOT COMPLETE, skipped: $skipped. Everything that did run passed."
} else {
    say "flow: all 4 steps passed, nothing skipped"
}
exit 0
