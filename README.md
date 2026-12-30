# Foodies — Food Wastage Reduction and Expiry Management

Flask app with login/register, a per-user food inventory dashboard,
expiry status prediction and donation recommendations.

Original project: https://github.com/shubhambelgaonkar042006/food-wasteges
This copy carries hosting fixes: secret key from the environment,
database in writable storage on Vercel with setup at startup, per-user
food items, CSRF-protected forms, server-side validation, and the
expiry model as plain Python rules instead of pandas/scikit-learn.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

## Deploy on Vercel

Import this repo in Vercel and set one environment variable before
deploying:

- `FOOD_WASTEGES_SECRET_KEY` — a long random value, kept only in
  Vercel's environment variables. Never commit it.

Note: on Vercel the SQLite database lives in temporary storage, so
accounts and items can reset. That is fine for a classroom demo.
For permanent data, move to an external Postgres database
(for example Neon or Supabase).
