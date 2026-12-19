"""Pure parsers for macOS command output. No I/O here: diagnostics call the Runner
and hand the text to these functions, which makes every parser unit-testable
against captured fixtures."""
