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

# Check the actual grid after the reference stripe extension and placement,
# instead of interpreting GeneratePDN's pre-extension connectivity warnings.
if {[info exists ::env(STEP_ID)] && $::env(STEP_ID) eq "OpenROAD.STAMidPNR-3" &&
    [llength [info commands check_power_grid]] &&
    [llength [get_cells -quiet engine.imem]]} {
    foreach net {VPWR VGND} {
        set errors "$::env(STEP_DIR)/post-extension-$net-grid-errors.rpt"
        set result [catch {check_power_grid -net $net -error_file $errors} message]
        puts "%OL_CREATE_REPORT post-extension-$net-grid-check.rpt"
        puts "Post-extension power grid $net return code: $result"
        puts $message
        puts "%OL_END_REPORT"
    }
}
