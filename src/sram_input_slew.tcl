# Called after Liberty, constraints, and extracted parasitics are loaded.
if {[info exists ::env(STEP_ID)] && $::env(STEP_ID) eq "OpenROAD.STAPostPNR"} {
    puts "%OL_CREATE_REPORT sram-input-slew.rpt"
    puts "SRAM loader input slews (ns)"
    foreach pin {{A_DIN[20]} {A_DIN[21]} {A_DIN[22]} {A_DIN[23]} A_WEN} {
        set pin_name engine.imem/$pin
        puts $pin_name
        if {[catch {report_slews $pin_name} message]} {
            puts "Slew report unavailable for $pin_name: $message"
        }
    }
    puts "%OL_END_REPORT"
}
