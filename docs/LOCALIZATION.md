# Localization

The notification emails are translated with gettext (Babel). Message ids are English; each language has a catalog
in `locales/<language>/LC_MESSAGES/messages.po`, compiled to `messages.mo`. Both are committed; the generated
`locales/messages.pot` template is git-ignored. A missing language or message falls back to English.

Choosing the language: `language:` in `config/email_texts.yml` (default `el`). One language per email.

Currently translated: the offboarding and onboarding emails (`backend/messaging/offboard_text.py`,
`backend/messaging/onboard_text.py`, `backend/messaging/email_texts.py`). Mark new strings with `gettext(...)` or `N_(...)` (from `backend.messaging.i18n`) and list the file
in `babel.cfg`.

## Workflow

```sh
uv run pybabel extract -F babel.cfg -k N_ --project=gyrobot -o locales/messages.pot .
uv run pybabel update -i locales/messages.pot -d locales     # merge new ids into every language
# edit locales/<language>/LC_MESSAGES/messages.po
uv run pybabel compile -d locales
```

A new language: `uv run pybabel init -i locales/messages.pot -d locales -l <code>`.

`locales/cron_descriptor/el_GR.po`/`.mo` is a separate, flat catalog used by the `cron_descriptor` library (the Greek
cron descriptions of `cronjob`, see `commands/openshift/cronjob.py`); it is not managed with the commands above.
