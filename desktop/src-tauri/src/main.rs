// Windows 上的 release 构建不要弹出控制台窗口；其它平台这个属性无效。
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    ipx_desktop_lib::run()
}
