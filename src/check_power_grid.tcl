# Read the routed database after fill, when both the SRAM stripes and cell rails exist.
source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb
source $::env(SCRIPTS_DIR)/openroad/common/set_power_nets.tcl

set block [ord::get_db_block]
set failed 0
set macros [list]
puts "%OL_CREATE_REPORT post-extension-power-grid.rpt"
foreach inst [$block getInsts] {
    if {[[$inst getMaster] getName] ne "RM_IHPSG13_1P_256x32_c2_bm_bist"} { continue }
    lappend macros [$inst getName]
    set connected 0
    foreach iterm [$inst getITerms] {
        set pin [[$iterm getMTerm] getName]
        if {$pin eq "VSS!"} {
            set expected $::env(GND_NET)
        } elseif {$pin in {VDD! VDDARRAY!}} {
            set expected $::env(VDD_NET)
        } else { continue }
        set net [$iterm getNet]
        if {$net eq "NULL" || [$net getName] ne $expected} {
            puts "FAIL [$inst getName]/$pin expected $expected"
            set failed 1
        } else {
            puts "PASS [$inst getName]/$pin -> $expected"
            incr connected
        }
    }
    if {$connected != 3} { set failed 1 }
}
puts "SRAM macros checked: [lsort $macros]"
if {[lsort $macros] ne [lsort $::env(VICARIUS_EXPECTED_SRAMS)]} {
    puts "FAIL unexpected SRAM inventory"
    set failed 1
}

foreach net [concat $::env(VDD_NETS) $::env(GND_NETS)] {
    set dbnet [$block findNet $net]
    if {$dbnet eq "NULL" || ![llength [$dbnet getSWires]]} {
        puts "FAIL $net has no special-wire grid"
        set failed 1
        continue
    }
    set errors "$::env(STEP_DIR)/post-extension-$net-grid-errors.rpt"
    if {[catch {check_power_grid -net $net -error_file $errors} message]} {
        puts "FAIL $net: $message"
        set failed 1
    } else {
        puts "PASS $net electrical connectivity"
    }
}
puts "Power-grid check return code: $failed"
puts "%OL_END_REPORT"
if {$failed} { error "Vicarius routed power-grid check failed" }
