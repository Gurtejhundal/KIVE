//! Context-aware sensitive path and content classification (M5.5 / KI-21).
//!
//! Separates explicit path policy from credential-value content detection so
//! ordinary library source code and docs mentioning words like "password",
//! "secret", or "credential" remain discoverable while actual secrets stay
//! protected and are never logged, cached, or emitted.

use std::path::Path;

/// Check explicit sensitive file names and extensions.
/// Never excludes normal library modules solely for containing words like
/// "auth", "signer", or "token" in their path.
pub fn path_policy(rel_path: &str) -> Option<&'static str> {
    let lower = rel_path.to_ascii_lowercase();
    let file_name = Path::new(&lower)
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or(&lower);
    if file_name == ".env"
        || file_name == ".envrc"
        || (file_name.starts_with(".env.")
            && !matches!(file_name, ".env.example" | ".env.sample" | ".env.template"))
    {
        return Some("restricted_env_file");
    }
    if matches!(
        file_name,
        ".netrc"
            | ".htpasswd"
            | "id_rsa"
            | "id_ed25519"
            | "id_ecdsa"
            | "id_dsa"
            | "credentials.json"
            | "credentials.py"
            | "service_account.json"
            | "service-account.json"
            | "secrets.json"
            | "secrets.yaml"
            | "secrets.yml"
            | "secrets.toml"
    ) {
        return Some("restricted_credential_file");
    }
    if matches!(
        Path::new(file_name).extension().and_then(|s| s.to_str()),
        Some("pem" | "key" | "p12" | "pfx" | "kdbx")
    ) {
        return Some("restricted_key_file");
    }
    None
}

/// Scan source bytes for actual credential material or hardcoded secret
/// assignments. Returns only a static reason code, never the matched value.
pub fn content_policy(text: &str) -> Option<&'static str> {
    if has_private_key_block(text) {
        return Some("restricted_private_key_block");
    }
    if has_known_token_prefix(text) {
        return Some("restricted_token_prefix");
    }
    if has_bearer_token(text) {
        return Some("restricted_bearer_token");
    }
    if has_hardcoded_secret_assignment(text) {
        return Some("restricted_secret_assignment");
    }
    None
}

fn has_private_key_block(text: &str) -> bool {
    let mut rest = text;
    while let Some(idx) = rest.find("-----BEGIN ") {
        let after = &rest[idx + "-----BEGIN ".len()..];
        let window = &after[..after.len().min(64)];
        if window.contains("PRIVATE KEY-----") || window.contains("PGP PRIVATE KEY BLOCK") {
            return true;
        }
        rest = after;
    }
    false
}

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

fn run_len(bytes: &[u8], start: usize, pred: fn(u8) -> bool) -> usize {
    bytes[start..].iter().take_while(|&&b| pred(b)).count()
}

fn is_tok_dash(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || b == b'-'
}

fn is_alnum(b: u8) -> bool {
    b.is_ascii_alphanumeric()
}

fn is_alnum_underscore(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

fn is_upper_alnum(b: u8) -> bool {
    b.is_ascii_uppercase() || b.is_ascii_digit()
}

fn is_alnum_dash(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-'
}

type TokenRule = (&'static [u8], usize, fn(u8) -> bool, bool);

fn has_known_token_prefix(text: &str) -> bool {
    let b = text.as_bytes();
    let prefixes: &[TokenRule] = &[
        (b"sk-", 20, is_tok_dash, false),
        (b"ghp_", 20, is_alnum, false),
        (b"gho_", 20, is_alnum, false),
        (b"ghu_", 20, is_alnum, false),
        (b"ghs_", 20, is_alnum, false),
        (b"github_pat_", 20, is_alnum_underscore, false),
        (b"AKIA", 16, is_upper_alnum, true),
        (b"AIza", 30, is_tok_dash, false),
        (b"xoxb-", 20, is_alnum_dash, false),
        (b"xoxp-", 20, is_alnum_dash, false),
        (b"xoxa-", 20, is_alnum_dash, false),
        (b"xoxs-", 20, is_alnum_dash, false),
    ];
    for &(prefix, min_len, pred, exact_boundary) in prefixes {
        let mut i = 0;
        while i + prefix.len() <= b.len() {
            if let Some(rel) = b[i..].windows(prefix.len()).position(|w| w == prefix) {
                let pos = i + rel;
                let left_ok = pos == 0 || !is_word_byte(b[pos - 1]);
                let after = pos + prefix.len();
                let n = run_len(b, after, pred);
                let right_ok = if exact_boundary {
                    n == min_len && (after + n == b.len() || !is_word_byte(b[after + n]))
                } else {
                    n >= min_len
                };
                if left_ok && right_ok {
                    return true;
                }
                i = after.max(pos + 1);
            } else {
                break;
            }
        }
    }
    false
}

fn has_bearer_token(text: &str) -> bool {
    let lower = text.to_ascii_lowercase();
    let needle = "bearer ";
    let mut start = 0;
    while let Some(rel) = lower[start..].find(needle) {
        let pos = start + rel;
        let after = pos + needle.len();
        let bytes = text.as_bytes();
        let n = run_len(bytes, after, |c| {
            c.is_ascii_alphanumeric() || matches!(c, b'.' | b'_' | b'-' | b'=')
        });
        if n >= 20 {
            return true;
        }
        start = after;
    }
    false
}

fn is_secret_ident(ident: &str) -> bool {
    let lower = ident.to_ascii_lowercase();
    matches!(
        lower.as_str(),
        "password"
            | "passwd"
            | "secret"
            | "secrets"
            | "secret_key"
            | "client_secret"
            | "session_secret"
            | "api_key"
            | "apikey"
            | "access_token"
            | "auth_token"
            | "private_key"
            | "private_key_pem"
            | "access_key_id"
            | "secret_access_key"
            | "db_password"
            | "client_token"
            | "secret_token"
            | "credential"
            | "credentials"
    ) || lower.ends_with("_api_key")
        || lower.ends_with("_secret_key")
        || lower.ends_with("_access_token")
        || lower.ends_with("_auth_token")
        || lower.ends_with("_private_key")
        || lower.ends_with("_private_key_pem")
        || lower.ends_with("_password")
        || lower.ends_with("_client_secret")
        || lower.ends_with("_session_secret")
        || lower.ends_with("_secret_access_key")
        || lower.ends_with("_access_key_id")
}

/// Strip Python string prefixes (`r`, `b`, `u`, `rb`, `br`, case-insensitive).
/// Rejects `f` prefixes because f-strings contain runtime expressions.
fn strip_str_prefix(s: &str) -> &str {
    let b = s.as_bytes();
    let mut i = 0;
    while i < b.len() && i < 2 && matches!(b[i], b'r' | b'R' | b'b' | b'B' | b'u' | b'U') {
        i += 1;
    }
    if i < b.len() && matches!(b[i], b'"' | b'\'') {
        &s[i..]
    } else {
        s
    }
}

/// Parse one escape-aware single- or triple-quoted Python literal starting at
/// `s[0]`, returning `(decoded_inner, remaining_slice)`.
fn parse_quoted_prefix(s: &str) -> Option<(String, &str)> {
    let s = strip_str_prefix(s);
    if s.starts_with("\"\"\"") || s.starts_with("'''") {
        let delim = &s.as_bytes()[..3];
        let rest = &s[3..];
        let bytes = rest.as_bytes();
        let mut i = 0;
        while i + 3 <= bytes.len() {
            if bytes[i] == b'\\' {
                i += 1;
                if let Some(ch) = rest.get(i..).and_then(|t| t.chars().next()) {
                    i += ch.len_utf8();
                } else {
                    break;
                }
                continue;
            }
            if &bytes[i..i + 3] == delim {
                return Some((rest[..i].to_owned(), &rest[i + 3..]));
            }
            if let Some(ch) = rest.get(i..).and_then(|t| t.chars().next()) {
                i += ch.len_utf8();
            } else {
                break;
            }
        }
        return None;
    }
    let quote = match s.as_bytes().first()? {
        b'"' => b'"',
        b'\'' => b'\'',
        _ => return None,
    };
    let rest = &s[1..];
    let bytes = rest.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'\\' {
            i += 1;
            if let Some(ch) = rest.get(i..).and_then(|t| t.chars().next()) {
                i += ch.len_utf8();
            } else {
                break;
            }
            continue;
        }
        if bytes[i] == quote {
            return Some((rest[..i].to_owned(), &rest[i + 1..]));
        }
        i += 1;
    }
    None
}

/// Extract concatenated literal string value from `rhs` (handles surrounding
/// parens, triple-quoted multiline strings, prefixes, escaped quotes, and
/// simple `"a" + "b"` literal concatenation).
fn extract_secret_rhs(mut rhs: &str) -> Option<String> {
    rhs = rhs.trim_start();
    if let Some(stripped) = rhs.strip_prefix('(') {
        rhs = stripped.trim_start();
    }
    let (mut acc, mut rem) = parse_quoted_prefix(rhs)?;
    loop {
        rem = rem.trim_start();
        if let Some(after_plus) = rem.strip_prefix('+') {
            let next = after_plus.trim_start();
            if let Some((part, rest)) = parse_quoted_prefix(next) {
                if acc.len().saturating_add(part.len()) <= 4096 {
                    acc.push_str(&part);
                }
                rem = rest;
                continue;
            }
        }
        break;
    }
    Some(acc)
}

fn has_hardcoded_secret_assignment(text: &str) -> bool {
    let mut in_docstring: Option<&str> = None;
    let mut offset = 0usize;
    while offset < text.len() {
        let line_end = text[offset..]
            .find('\n')
            .map_or(text.len(), |rel| offset + rel);
        let raw_line = text[offset..line_end].trim_end_matches('\r');
        let next_offset = if line_end < text.len() {
            line_end + 1
        } else {
            text.len()
        };
        let line = raw_line.trim_start();
        if let Some(delim) = in_docstring {
            if line.contains(delim) {
                in_docstring = None;
            }
            offset = next_offset;
            continue;
        }
        if line.starts_with("\"\"\"") || line.starts_with("'''") {
            let delim = &line[..3];
            if !line[3..].contains(delim) {
                in_docstring = Some(delim);
            }
            offset = next_offset;
            continue;
        }
        if line.is_empty() || line.starts_with('#') {
            offset = next_offset;
            continue;
        }
        // Check non-empty secret default arguments (`def connect(password="s3cr3tValue!99"):`).
        if line.starts_with("def ") || line.starts_with("async def ") {
            if has_secret_default_arg(line) {
                return true;
            }
            offset = next_offset;
            continue;
        }
        if line.starts_with("class ") {
            offset = next_offset;
            continue;
        }
        // Check simple dict-literal entries like `{"password": "s3cr3tValue!99"}`.
        if has_secret_dict_entry(line) {
            return true;
        }
        let line_no_export = line.strip_prefix("export ").map_or(line, str::trim_start);
        let Some(eq_rel) = line_no_export.find('=') else {
            offset = next_offset;
            continue;
        };
        let lhs = &line_no_export[..eq_rel];
        let rhs_abs_start = offset
            + (raw_line.len() - line.len())
            + (line.len() - line_no_export.len())
            + eq_rel
            + 1;
        let rhs = &text[rhs_abs_start..];
        if rhs.starts_with('=') {
            offset = next_offset;
            continue;
        }
        let lhs_trim = lhs.trim_end();
        if lhs_trim.ends_with(['!', '<', '>', '+', '-', '*', '/', '|', '&', '^']) {
            offset = next_offset;
            continue;
        }
        // Allow optional simple type annotation (`password: str = "..."`).
        let target_lhs = lhs_trim
            .split_once(':')
            .map_or(lhs_trim, |(name, _ann)| name.trim_end());
        if !target_lhs
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'.')
            || target_lhs.is_empty()
        {
            offset = next_offset;
            continue;
        }
        let ident = target_lhs.rsplit('.').next().unwrap_or(target_lhs);
        if is_secret_ident(ident) {
            if let Some(val) = extract_secret_rhs(rhs) {
                if is_secret_literal_value(ident, &val) {
                    return true;
                }
            }
        }
        offset = next_offset;
    }
    false
}

fn has_secret_default_arg(line: &str) -> bool {
    let mut rest = line;
    while let Some(eq_idx) = rest.find('=') {
        if rest[eq_idx + 1..].starts_with('=') {
            rest = &rest[eq_idx + 2..];
            continue;
        }
        let before = rest[..eq_idx].trim_end();
        let before_no_ann = before
            .rsplit_once(':')
            .map_or(before, |(n, _)| n.trim_end());
        let ident_start = before_no_ann
            .rfind(|c: char| !c.is_ascii_alphanumeric() && c != '_')
            .map_or(0, |i| i + 1);
        let ident = &before_no_ann[ident_start..];
        let after = &rest[eq_idx + 1..];
        if is_secret_ident(ident) {
            if let Some(val) = extract_secret_rhs(after) {
                if is_secret_literal_value(ident, &val) {
                    return true;
                }
            }
        }
        rest = after;
    }
    false
}

fn has_secret_dict_entry(line: &str) -> bool {
    let mut rest = line;
    while let Some(colon_idx) = rest.find(':') {
        let before = rest[..colon_idx].trim_end();
        let after = rest[colon_idx + 1..].trim_start();
        if (before.ends_with('"') || before.ends_with('\''))
            && (after.starts_with('"')
                || after.starts_with('\'')
                || strip_str_prefix(after) != after)
        {
            let q = before.as_bytes()[before.len() - 1];
            if let Some(k_start) = before[..before.len() - 1].rfind(q as char) {
                let key = &before[k_start + 1..before.len() - 1];
                if is_secret_ident(key) {
                    if let Some(val) = extract_secret_rhs(after) {
                        if is_secret_literal_value(key, &val) {
                            return true;
                        }
                    }
                }
            }
        }
        rest = &rest[colon_idx + 1..];
    }
    false
}

fn is_secret_literal_value(ident: &str, val: &str) -> bool {
    if val.is_empty() {
        return false;
    }
    let lower = val.to_ascii_lowercase();
    // Preserve conservative existing protection for explicit API_KEY literals (M1/M3 contract).
    if lower != "none"
        && lower != "null"
        && !val.starts_with('<')
        && !val.starts_with("${")
        && !val.contains("%(")
        && ident.to_ascii_lowercase().contains("api_key")
        && val.len() >= 4
    {
        return true;
    }
    if val.len() < 8 {
        return false;
    }
    if val.contains('<')
        || val.contains("${")
        || val.contains("***")
        || lower.contains("xxxx")
        || lower.contains("00000000")
        || lower == "changeme"
        || lower == "placeholder"
        || lower == "example"
        || lower == "dummy_value"
        || lower == "your_secret_here"
        || lower == "your_password_here"
    {
        return false;
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordinary_code_and_docs_stay_discoverable() {
        assert_eq!(path_policy("bottle.py"), None);
        assert_eq!(path_policy("src/itsdangerous/signer.py"), None);
        assert_eq!(path_policy("src/requests/auth.py"), None);
        assert_eq!(
            content_policy(
                "# credential comment\ndef sign(secret_key, password=''):\n    return secret_key\n"
            ),
            None
        );
        assert_eq!(
            content_policy(
                "\"\"\"Manages user password and secret_key handling.\"\"\"\nDEBUG = False\n"
            ),
            None
        );
        assert_eq!(content_policy("password = os.environ.get('PW')\n"), None);
        assert_eq!(
            content_policy("if secret == 'something':\n    pass\n"),
            None
        );
        assert_eq!(content_policy("password = \"<your-password>\"\n"), None);
    }

    #[test]
    fn real_secrets_and_explicit_paths_are_restricted() {
        assert!(path_policy(".env").is_some());
        assert!(path_policy("config/.env.production").is_some());
        assert_eq!(path_policy(".env.example"), None);
        assert!(path_policy("credentials.py").is_some());
        assert!(path_policy("certs/server.pem").is_some());
        assert!(path_policy("id_rsa").is_some());
        assert!(content_policy("-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA").is_some());
        assert!(content_policy("TOKEN = 'sk-1234567890abcdefghijklmnop'\n").is_some());
        assert!(content_policy("GH = 'ghp_1234567890abcdefghijklmnop'\n").is_some());
        assert!(content_policy("AWS = 'AKIAIOSFODNN7EXAMPLE'\n").is_some());
        assert!(
            content_policy("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9\n")
                .is_some()
        );
        assert!(content_policy("API_KEY = 'example'\n").is_some());
        assert!(content_policy("password = 's3cr3tValue!99'\n").is_some());
        assert!(content_policy("SECRET_KEY = \"prod9f8a7b6c5d4e3f\"\n").is_some());
    }
}
