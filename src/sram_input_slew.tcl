# Called after Liberty, constraints, and extracted parasitics are loaded.
if {[info exists ::env(STEP_ID)] &&
    ($::env(STEP_ID) eq "OpenROAD.STAPostPNR" ||
     [string match "OpenROAD.STAMidPNR*" $::env(STEP_ID)])} {
    puts "%OL_CREATE_REPORT sram-input-slew.rpt"
    puts "SRAM input slews (ns)"
    set pins {A_WEN A_MEN A_REN A_CLK}
    for {set bit 0} {$bit < 32} {incr bit} {
        lappend pins [format {A_DIN[%d]} $bit]
    }
    for {set bit 0} {$bit < 8} {incr bit} {
        lappend pins [format {A_ADDR[%d]} $bit]
    }
    foreach instance {engine.imem engine_b.imem event_recorder.memory waveform_recorder.memory} {
        if {[llength [get_cells -quiet $instance]] == 0} { continue }
        foreach pin $pins {
            set pin_name "$instance/$pin"
            puts $pin_name
            if {[catch {report_slews $pin_name} message]} {
                puts "Slew report unavailable for $pin_name: $message"
            }
        }
    }
    puts "%OL_END_REPORT"
}

# Electrical connectivity is checked by Project.CheckPowerGrid on the routed ODB.
