# Security Policy

## Reporting vulnerabilities
Do not disclose tokens, passwords, camera credentials, Telegram credentials, private photos, or personal information in public issues. Use GitHub's private vulnerability reporting feature when enabled, or contact the repository owner privately. Include affected version/commit, impact, prerequisites, and a minimal reproduction.

## Secrets and repository hygiene
- Never commit .env, runtime data, SQLite databases, camera images, Fernet keys, access tokens, or local backups.
- Keep KUNCI_ENKRIPSI in the hosting provider's secret store. Back it up securely and separately from the database.
- Rotate any credential that may have been exposed. Removing a secret from the current source file does not revoke it.
- Keep GitHub repository visibility Private unless there is a deliberate, reviewed decision to publish code and all historical content.

## Deployment controls
- Serve public traffic over HTTPS only.
- Use a persistent disk for SQLite, account data, encrypted credentials, and evidence photos.
- Run a single application instance while the data layer is SQLite on a local persistent disk. Do not horizontally scale it.
- Keep KAMERA_IZINKAN_PRIVAT and KAMERA_IZINKAN_CGNAT disabled on a public cloud deployment unless an authenticated private network path has been designed and tested.
- Never expose IP Webcam or CCTV ports directly to the public internet. Use a VPN, authenticated relay, or edge agent.
- Review Dependabot alerts and CI dependency audit results before merging updates.
- Back up and test restoration of SQLite files, photos, and encryption keys.

## Operational safety
This application is an aid to monitoring, not a medical device and not a replacement for direct human supervision. Operators must verify camera connectivity, field of view, event notifications, and an independent emergency procedure.

## Known limitations
- Content-Security-Policy: scripts are served from `/aset/` and `script-src` is `'self'` (no inline scripts, no inline event-handler attributes). `style-src` still allows `'unsafe-inline'` because pages use `<style>` blocks and `style=` attributes; moving them to files is the next hardening step.
- Registration answers 409 when a username or email is already taken, so an account's existence can still be probed. Removing this requires email verification. Mitigation in place: per-IP and global (all-IP) failed-registration limits; the global limit can briefly block new sign-ups during a probing burst.
- Git history of the initial commit still contains the removed pre-multiuser backup folders. A history scan found no tokens or private keys in them; rewriting history was not done.
- GitHub Actions are pinned to commit SHAs. Update them deliberately (Dependabot can propose bumps).
