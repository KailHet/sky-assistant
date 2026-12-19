# Localization

Sky's web interface strings live here, one JSON file per language:

| File | Language |
|------|----------|
| `en.json` | English (default / fallback) |
| `ru.json` | Русский |

The UI language is chosen in **Settings → Interface language** (`Interface language` / `Язык интерфейса`):

- **Auto (system language)** — the server reads the browser's `Accept-Language` header and picks the best matching file; if nothing matches, English is used.
- A specific language — always use that file.

The language can also be stored directly in `~/.sky/config.json` as `"ui_language": "en"` (values: `"auto"`, `"en"`, `"ru"`, or any language code from this folder).

## How to add a new language

1. Copy `en.json` to `<code>.json`, e.g. `de.json`, `es.json`, `fr.json`.
   The file name is the language code (`^[a-z0-9_-]{2,20}$`).
2. In the copy, change `meta`:
   ```json
   "meta": { "code": "de", "name": "German", "native_name": "Deutsch" }
   ```
   `native_name` is what users see in the language dropdown.
3. Translate the values. Do **not** rename keys — the same set of keys is used in every file. The section `ui` holds the interface strings; `voice_engines`, `voice_models` and `actions` translate the labels of speech engines/models and preset actions that the server sends in Russian/English.
4. Restart Sky (or just refresh the page — the server rescans this folder on every `/api/i18n` request). The new language appears in **Settings → Interface language**.

Missing keys automatically fall back to `en.json`, so partial translations are fine — you can translate section by section and use `en.json` for the rest.

## Placeholders

Some strings contain `{name}` placeholders (`{n}`, `{engine}`, `{error}`, ...). Keep them as-is — they are filled in by the interface. Strings ending in `_html` (e.g. `key_hint_html`) may contain simple HTML (`<code>`, `<b>`, `<a>`); keep the tags valid.

## Checking a translation

Run the test suite — it verifies that all localization files are valid JSON, that the key sets of `en.json` and `ru.json` match, and that the language resolution works:

```
python -m unittest discover -s tests -q
```

## Notes

- `en.json` is the fallback: if a key is missing in another language, the English string is shown.
- Formatting placeholders not marked in the source (like the HTML tag in `key_hint_html`) are optional; simply keep the ones present in `en.json`.
- Server-side log messages and agent descriptions are not translated — only the web interface.
