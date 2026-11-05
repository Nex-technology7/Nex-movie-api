# Email/password accounts (alongside GitHub)
* **Availability:** sign-up needs the optional **Email (Resend)** integration to be *enabled* (verification emails). Without it the UI says email sign-up is unavailable; GitHub sign-in is unaffected. Existing verified accounts can still sign in.
* **Hashing:** scrypt (N=2¹⁵, r=8, p=1, 16-byte salt) from the standard library; constant-time verify; absent users cost the same work. **Policy:** ≥10 chars (`PASSWORD_MIN_LENGTH`), ≤128, not a common/repetitive password, must not contain the email name.
* **Verification:** random 256-bit link token, stored hashed, single use, 24 h. Login is refused until verified (shown only after a correct password).
* **Reset:** 1 h single-use token, newer link invalidates older; completing it marks the email verified (mailbox control) and **revokes every session**. **Change password** (Settings) also revokes all sessions and issues a fresh one.
* **No enumeration:** register / forgot / resend answer identically for known and unknown addresses; login errors are generic.
* **Throttling (shared in the database):** per IP and per email on register, login, resend, forgot, change.
* **Pre-hijacking defence:** an unverified registration never keeps an address against its owner. If the real owner signs in with GitHub (verified email) the squatter is deleted; if two unverified registrations race, the newer replaces the older.
* **Same person, two methods:** if GitHub's *verified* email equals a *verified* local account's email, the GitHub identity is attached to that account (both mailboxes proven). Two different existing accounts are never merged.
* **CSRF/abuse:** unauthenticated POSTs accept JSON only and enforce the Origin header; console writes require the session CSRF token.
## Admin by email (`ADMIN_BOOTSTRAP_EMAIL`)
Matches the **verified** `emailLower` of the account — GitHub's verified email, a clicked verification link, or a completed reset. Unverified registrations get nothing; a GitHub username is never compared; the check runs server-side per request and stores nothing (remove the variable → privilege disappears). Existing accounts qualify automatically as soon as their verified email matches (V1 accounts are marked verified by the migration because V1 stored only GitHub-verified emails).
