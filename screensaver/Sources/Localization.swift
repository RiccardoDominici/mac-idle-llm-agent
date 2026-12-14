import Foundation

/// Translated text. The key is the English text itself, so English needs no table and a missing
/// translation shows English. Placeholders are positional (`%1$@`, `%2$ld`) so a translation may
/// reorder them; the build checks that every language has every key with the same placeholders
/// (screensaver/l10n_check.py). Only text shown on screen goes through here: never a value compared
/// in code, sent to the agent or matched against what the agent writes.
enum Localization {
    /// The selftests compare against English texts; they set this so the system language does not matter.
    static var forceEnglish = false

    static func text(_ key: String) -> String {
        forceEnglish ? key : Bundle.main.localizedString(forKey: key, value: key, table: nil)
    }

    /// The translation of a text that comes from the agent (a task type's label, a setting's help),
    /// looked up under a stable id such as "type.generic.label". Agent texts without a translation,
    /// a type added later for example, are shown as the agent wrote them.
    static func agentText(_ id: String, _ english: String) -> String {
        if forceEnglish || english.isEmpty { return english }
        let sentinel = "\u{1}"
        let found = Bundle.main.localizedString(forKey: id, value: sentinel, table: nil)
        return found == sentinel ? english : found
    }
}

/// `L("Stop working")`; `L("Step %1$ld of %2$ld", n, total)`. Integers are passed as Int (`%ld`),
/// texts as String (`%@`), decimals as Double (`%.1f`).
func L(_ key: String) -> String { Localization.text(key) }

func L(_ key: String, _ arguments: CVarArg...) -> String {
    String(format: Localization.text(key), locale: Localization.forceEnglish ? Locale(identifier: "en_US_POSIX") : Locale.current,
           arguments: arguments)
}
