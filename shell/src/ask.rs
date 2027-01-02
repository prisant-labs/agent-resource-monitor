//! Messages and questions, as plain boxes of Windows. The test copy shows none, so that no test waits for a click.

#[cfg(not(feature = "test-copy"))]
mod boxes {
    use windows::core::HSTRING;
    use windows::Win32::UI::WindowsAndMessaging::{
        MessageBoxW, IDYES, MB_ICONQUESTION, MB_ICONWARNING, MB_OK, MB_SETFOREGROUND, MB_YESNO, MESSAGEBOX_STYLE,
    };

    use crate::names;

    fn show(text: &str, style: MESSAGEBOX_STYLE) -> bool {
        // SAFETY: both texts live until the box is closed.
        unsafe { MessageBoxW(None, &HSTRING::from(text), &HSTRING::from(names::NAME), style | MB_SETFOREGROUND) == IDYES }
    }

    pub fn yes(question: &str) -> bool {
        show(question, MB_YESNO | MB_ICONQUESTION)
    }

    /// Show a message and wait until it is closed.
    pub fn tell(text: &str) {
        show(text, MB_OK | MB_ICONWARNING);
    }
}

#[cfg(feature = "test-copy")]
mod boxes {
    /// The test says beforehand what the person answers.
    pub fn yes(question: &str) -> bool {
        let answer = crate::names::answer();
        eprintln!("{question}\n{}", if answer { "Yes" } else { "No" });
        answer
    }

    pub fn tell(text: &str) {
        eprintln!("{text}");
    }
}

pub use boxes::*;

/// Show a message without waiting for it to be closed.
pub fn complain(text: &str) {
    #[cfg(feature = "test-copy")]
    tell(text);
    #[cfg(not(feature = "test-copy"))]
    {
        eprintln!("{text}");
        let text = text.to_string();
        std::thread::spawn(move || tell(&text));
    }
}
