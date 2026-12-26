use rfd::{FileDialog, MessageButtons, MessageDialog, MessageDialogResult, MessageLevel};
use std::path::{Path, PathBuf};

pub fn show_error(title: &str, message: &str) {
    MessageDialog::new()
        .set_level(MessageLevel::Error)
        .set_title(title)
        .set_description(message)
        .set_buttons(MessageButtons::Ok)
        .show();
}

pub fn show_info(title: &str, message: &str) {
    MessageDialog::new()
        .set_level(MessageLevel::Info)
        .set_title(title)
        .set_description(message)
        .set_buttons(MessageButtons::Ok)
        .show();
}

pub fn confirm_safe_upgrade(from_rev: &str, to_rev: &str) -> bool {
    let desc = format!(
        "检测到当前本地数据库版本为 {from_rev}，需要升级至 {to_rev}。\n\n\
         启动器将先自动创建完整备份并校验通过，然后再执行安全升级；若备份或校验失败，原数据不会被修改。\n\n\
         是否立即备份并升级？"
    );
    matches!(
        MessageDialog::new()
            .set_level(MessageLevel::Warning)
            .set_title("太夷智库 - 数据库安全升级")
            .set_description(desc)
            .set_buttons(MessageButtons::OkCancelCustom("备份并升级".to_string(), "取消".to_string()))
            .show(),
        MessageDialogResult::Ok | MessageDialogResult::Yes | MessageDialogResult::Custom(_)
    )
}

pub fn confirm_exit_with_active_task(task_name: &str) -> bool {
    let desc = format!(
        "当前有后台任务正在执行（{task_name}）。\n\n\
         立即退出将中断该任务（未完成的付费任务下次启动后将冻结等待手动核对）。确定要退出太夷智库吗？"
    );
    matches!(
        MessageDialog::new()
            .set_level(MessageLevel::Warning)
            .set_title("太夷智库 - 确认安全退出")
            .set_description(desc)
            .set_buttons(MessageButtons::YesNo)
            .show(),
        MessageDialogResult::Yes | MessageDialogResult::Ok
    )
}

pub fn pick_directory(title: &str, initial_dir: Option<&Path>) -> Option<PathBuf> {
    let mut dialog = FileDialog::new().set_title(title);
    if let Some(dir) = initial_dir {
        if dir.is_dir() {
            dialog = dialog.set_directory(dir);
        }
    }
    dialog.pick_folder()
}
