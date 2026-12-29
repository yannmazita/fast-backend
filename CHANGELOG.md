# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0.0, a new minor
version can contain breaking changes.

## 0.2.0 - 2026-12-29

### Security

- **Users could give themselves any role, including administrator.** `PATCH /users/me`
  accepted `roles` and `is_active`. It now accepts only `username` and `email`. All
  projects based on an earlier version are affected: apply this fix, and check which
  accounts have elevated roles.
- **Users could take over a later Google or Apple login.** Users can enter any email
  address, and the first login with that address opened their account. Logins are now
  linked only by addresses that Google or Apple verified. An existing account may
  already be shared this way: look for users with several `oauth_accounts` whose
  `provider_email` differ, and for users with a password and an OAuth account.
- Only access tokens are accepted as access tokens.
- A login checks the password before the account status, so a wrong password no longer
  reveals that an account is blocked, or enables a disabled one.
- Unhandled errors are logged without headers, cookies and query strings.
- Blocked users can no longer delete their account, and their ban with it.

### Upgrading from 0.1.0

1. **Run the migrations yourself.** `scripts/startup.sh` no longer does. Run
   `scripts/migrate.sh` once before each new version starts.
2. **Set `ORIGIN_AUTH` in staging and production**, and let your proxy send it as the
   `x-origin-auth` header. Without the setting, the application does not start;
   without the header, requests get a 403.
3. **Remove `INACTIVE_REGISTERED_ACCOUNT_CLEANUP_DAYS`** from `.env` if you set it.
   An unknown setting in that file prevents the start.
4. **Start the server with `python -m src.main`.** `X-Forwarded-*` headers are
   ignored unless `ORIGIN_AUTH` is set.
5. In your own code, replace `GCSClient.validate_uploaded_image` with
   `promoted_image`, `UserRepository.get_guest_by_ip` with the guest cookie, and
   `UserService.export_user_data` with `OwnDataService.export`.

A Google or Apple login no longer opens an account that has only a password and the
same email address, such as the administrator's.

Existing guests get a new account at their next guest login, because accounts are no
longer found by IP address.

### Added

- Cloud SQL connections with IAM authentication, and a separate database role for the
  application (`POSTGRES_RUNTIME_USER`).
- Origin authentication, and client addresses from trusted proxies only.
- A limit on new guest accounts per network (`MAX_GUESTS_PER_NETWORK`).
- Uploads through a temporary prefix, validated and stored without hidden details such
  as the location of a photo.
- Signed URLs on Cloud Run, and signed download URLs.
- `cleanup-users --dry-run`, `ROOT_PATH`, `PRODUCT_NAME` and `SUPPORT_EMAIL`.
- Tests on a real PostgreSQL, and a workflow that tests and lints pull requests.

### Changed

- Each browser has its own guest account. Before, everyone behind one IP address
  shared one.
- A refresh token works for 30 more seconds after it was exchanged.
- The application does not start if the superuser cannot be created.
- `cleanup-users` deletes expired sessions, keeps registered users who are inactive,
  and deletes guests after 30 days instead of 15. Logins and session renewals count
  as activity.
- The data export contains sessions and the stored address, and no longer the IDs of
  moderators.
- Bans stay when the moderator who issued or lifted them is deleted.

## 0.1.0

First version, without a tag.
