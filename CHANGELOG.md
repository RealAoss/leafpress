# Changelog

## 0.2.0 - 2026-12-01

- Full Arabic interface with a right-to-left layout. Switch with the
  *English* / *العربية* buttons in the sidebar; the app starts in Arabic when
  the system language is Arabic and remembers the choice. Page counts use the
  correct Arabic plural forms; file names, paths and page lists stay left to
  right.
- Error messages now carry a stable code and their values, so the window shows
  them in the chosen language, including page-range errors such as
  "page 12 is past the end".
- Page sizes in Info and clean are shown in the chosen language
  (for example "A4 portrait").
- "Check for updates" button: one request to GitHub, only when you click it,
  with a link to the release page when a newer version exists. Nothing is sent
  at start-up.
- The window works at 720 pixels wide in both languages.
- Screenshots in the README.

## 0.1.0 - 2026-11-30

First version: one window with four PDF tools (merge, split / extract, rotate
and delete pages, info and clean metadata) for Windows and macOS, built by
GitHub Actions. Opens password-protected PDFs with the password you type.
