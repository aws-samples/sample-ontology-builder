# Unicode app-name security data

`security.json` contains Scripts 17.0.0, confusables 18.0.0 and
Default_Ignorable_Code_Point from DerivedCoreProperties 17.0.0.
`manifest.json` pins each source URL, version, SHA-256 and the generated file SHA-256.
The runtime verifies the generated hash before loading any policy data.
No policy data is fetched at runtime. LICENSE.txt is the Unicode License v3.

From the repository root:

```sh
.venv/bin/python scripts/generate_oauth_unicode.py --source-dir /tmp/knoria-unicode-sources --download --check
```

`--download` only downloads missing source files, verifying their reviewed hashes before saving.
Omit it for an offline rebuild/check. Without `--check`, the script writes `security.json` only
if the result matches the reviewed output hash. Source and output manifest changes require review;
an upstream update is never silently adopted.
