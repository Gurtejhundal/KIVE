# KIVE Context-Aware Security Policy (`KI-21` Resolution)

**Module:** `crates/engine/src/sensitive.rs` · **Policy generation:** `python-flat-v4/ts-0.27.3/python-0.25.0/values-v1`.

Replaces the legacy M1–M5.4 blanket substring filter (`workspace::sensitive(&text)`), which silently dropped **`11 / 66` (`16.7%`)** ordinary open-source Python library files (`bottle.py`, `six.py`, `itsdangerous/signer.py`, `requests/auth.py`, `click/core.py`, etc.) merely for mentioning words like `"password"` or `"secret"`.

---

## 1. Separated Policy Layers

| Layer | Responsibility | Output / Behavior |
|---|---|---|
| **1. Discovery (`Inventory::open`)** | Enumerate regular non-link files safely within bounds; honor `.gitignore`/`.ignore`; apply `path_policy`. | Lists normal `.py` modules regardless of words like `signer`, `auth`, or `password`. Records explicitly restricted paths in `restricted: BTreeMap<String, &'static str>` — **never silently dropped**. |
| **2. Content Access (`Inventory::read_rel`)** | Open with no-follow + hard-link checks (`nlink == 1`), enforce `256 KiB` file cap, run `content_policy`. | Protects files containing actual credential material; stores only a static reason code (never the secret bytes). |
| **3. Verification (`verifier::inspect`)** | Resolve bindings only from unrestricted modules within `python-flat-v4`. | If the target or any transitive dependency is restricted, returns `Response::Restricted { path, reason }` — never verifies, caches, or exposes a value. |
| **4. External Disclosure (`search::find`, MCP, CLI, caches)** | Surface explicit `restricted` states or `omitted: ["<path>: restricted (<reason>)"]`. | Restricted content is never stored in SQLite, L1 `MemoryCache`, logs, MCP payloads, or benchmark artifacts. |

---

## 2. Explicit Path Policy (`path_policy`)

Restricts only high-confidence secret filenames and extensions:
- `.env` and `.env.*` (excluding `.env.example`, `.env.sample`, `.env.template`).
- `.netrc`, `.htpasswd`, `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`, `credentials.json`, `credentials.py`, `service_account.json`, `service-account.json`.
- Extensions: `.pem`, `.key`, `.p12`, `.pfx`, `.kdbx`.

Normal library modules (`bottle.py`, `six.py`, `itsdangerous/signer.py`, `requests/auth.py`, `click/core.py`) are **never** excluded by filename alone.

---

## 3. Content Policy (`content_policy`)

Detects concrete credential material using a deterministic ASCII scanner (zero regex crate dependency):
1. **Private key PEM blocks:** `-----BEGIN ` followed within 48 bytes by `PRIVATE KEY-----` or `PGP PRIVATE KEY BLOCK`.
2. **Known high-confidence token prefixes:** `sk-`, `ghp_`, `gho_`, `ghu_`, `ghs_`, `github_pat_`, `AKIA` (exact 16 uppercase alnum boundary), `AIza`, `xox[bpas]-` with minimum token-length checks.
3. **Bearer authorization literals:** `Authorization: Bearer ` / `bearer <len>=20>`.
4. **Hardcoded secret literal assignments:** simple assignment statements targeting secret-named identifiers (`password`, `passwd`, `secret`, `secret_key`, `client_secret`, `api_key`, `apikey`, `access_token`, `auth_token`, `private_key`, `credential`, `credentials`, or `*_api_key`, `*_secret_key`, etc.) assigned quoted non-empty literals:
   - Explicit `api_key` literals (`len >= 4`, non-placeholder) stay protected to preserve existing M1/M3 contracts (`auth.py: API_KEY = 'example'`).
   - Other secret-named assignments require `len >= 8` and reject obvious placeholders (`<...>`, `${...}`, `***`, `xxxx`, `00000000`, `changeme`, `placeholder`, `example`, `dummy_value`, `your_secret_here`, `your_password_here`).
   - Comments, docstrings, function parameter defaults (`def sign(secret_key, password='')`), type annotations (`secret_key: str`), equality comparisons (`==`), and dynamic lookups (`os.environ.get('PW')`) remain **discoverable**.

---

## 4. Residual Limits (Honest Disclosure)

- Obfuscated/encoded/runtime-assembled secrets (e.g., base64 blobs split across lines) are outside static pattern detection; KIVE still relies on operator-controlled workspace selection and `.gitignore` hygiene.
- A non-Python `.env` file does not block unrelated Python modules from verification, but is surfaced explicitly in `find_source` `omitted` entries.
- No symlink, Windows reparse point, or multi-hard-link file is ever followed or read.
