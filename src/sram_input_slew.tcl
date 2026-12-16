# Called after Liberty, constraints, and extracted parasitics are loaded.
if {[info exists ::env(STEP_ID)] && $::env(STEP_ID) eq "OpenROAD.STAPostPNR"} {
    puts "%OL_CREATE_REPORT sram-input-slew.rpt"
    puts "SRAM loader input slews (ns)"
    foreach bit {20 21 22 23} {
        set pin_name [format {engine.imem/A_DIN[%d]} $bit]
        puts $pin_name
        if {[catch {report_slews $pin_name} message]} {
            puts "Slew report unavailable for $pin_name: $message"
        }
    }
    puts "%OL_END_REPORT"
}
