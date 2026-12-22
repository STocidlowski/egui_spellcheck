use eframe::egui;
use egui_spellcheck::{
    SpellCheckTextEdit,
    license_ui,
};

fn main() -> eframe::Result<()> {
    // Build the spelling/grammar engines up front (on a background thread
    // natively) so the first check doesn't stall the UI. The per-check work
    // then also runs off the UI thread, so editing stays responsive.
    egui_spellcheck::prewarm();

    eframe::run_native(
        "egui_spellcheck demo",
        eframe::NativeOptions::default(),
        Box::new(|_| Ok(Box::<SpellcheckDemo>::default())),
    )
}

struct SpellcheckDemo {
    title: String,
    note: String,
    show_license: bool,
}

impl Default for SpellcheckDemo {
    fn default() -> Self {
        Self {
            title: "Follow-up notee".to_owned(),
            note: "They is feeling nausia after taking metformin. Reviewed labs, Quantaferon negative.\n\nRight-click an underlined word to see spelling or grammar suggestions.".to_owned(),
            show_license: false,
        }
    }
}

impl eframe::App for SpellcheckDemo {
    fn ui(&mut self, ui: &mut egui::Ui, _: &mut eframe::Frame) {
        egui::CentralPanel::default().show(ui, |ui| {
            ui.heading("egui_spellcheck");
            ui.label("Edit the sample note, then right-click an underlined word for suggestions.");

            ui.separator();
            ui.weak("Example 'SpellCheckTextEdit::singleline':");
            SpellCheckTextEdit::singleline(&mut self.title)
                .hint_text("Note title")
                .desired_width(f32::INFINITY)
                .id_salt("demo-title")
                .show(ui);

            ui.separator();
            ui.weak("Example 'SpellCheckTextEdit::multiline':");
            SpellCheckTextEdit::multiline(&mut self.note)
                .hint_text("Write a note")
                .desired_width(f32::INFINITY)
                .desired_rows(8)
                .id_salt("demo-note")
                .show(ui);

            ui.separator();
            ui.add_space(12.0);

            if ui.button("Restore sample text").clicked() {
                *self = Self::default();
            }

            ui.add_space(12.0);

            #[cfg(feature = "medical-en")]
            ui.small("Medical terminology is enabled for this build.");
            #[cfg(not(feature = "medical-en"))]
            ui.small("Medical terminology is disabled. Run with `--features medical-en` to enable it.");

            if ui.button("Show license").clicked() {
                self.show_license = !self.show_license;
            }
            if self.show_license {
                egui::Window::new("License and attribution")
                    .collapsible(false)
                    .open(&mut self.show_license)
                    .default_size([400.0, 500.0])
                    .vscroll(true)
                    .show(ui.ctx(), |ui| {
                        license_ui(ui);
                    });
            }
        });
    }
}
