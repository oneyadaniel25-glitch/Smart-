# SMART — starter social platform

A dark-themed Flask social-network MVP with accounts, profiles, posts, image/video uploads, stories, likes, comments, following, reporting and an admin page. It also includes a basic installable-web-app manifest.

## Run in Termux

1. Install Python and create a folder:
   ```sh
   pkg update
   pkg install python git
   mkdir -p ~/SMART
   cd ~/SMART
   ```
2. Put the project files in this folder (keep the `templates` and `static` folders).
3. Install dependencies:
   ```sh
   pip install -r requirements.txt
   ```
4. Set a stable secret and your owner username. Use your own private username:
   ```sh
   export SMART_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
   export SMART_OWNER_USERNAME="your_private_owner_username"
   ```
5. Start:
   ```sh
   python app.py
   ```
6. Open `http://127.0.0.1:8080` in your phone browser and register using the exact owner username you configured.

Keep the Termux session running while testing. This address is local to your phone; it is not a public website.

## Verification rule

For automatic 1,000-follower verification during the first 21 days after launch, set `SMART_LAUNCH_TIME` to the launch timestamp in ISO format before starting the server, for example:
```sh
export SMART_LAUNCH_TIME="2026-11-20T09:00:00+03:00"
```
The app counts distinct follower accounts. The admin can also grant or revoke the tick manually. Do not claim verification is an official Instagram/Facebook/TikTok/X badge; this is SMART's own badge.

## Important before public launch

This is a learning/MVP build, not production-ready. Before opening it to the public, add CSRF protection, rate limiting, stronger upload inspection and scanning, moderation workflows, privacy settings, account deletion, backups, HTTPS, secure persistent secrets, logging, and a proper production server/database. Test on a private staging deployment first.

Payments are intentionally not switched on in this starter. Real M-Pesa or international payments require a registered merchant/business setup, server-side provider integration, signed callbacks, transaction verification, refund/support rules and adult/guardian involvement. Never publish personal payment details or ask users to send money to a personal number. Music streaming requires licensing or an authorized music provider.

The web app can be installed as a PWA in compatible browsers. A signed Android APK still needs a separate packaging/build step (for example, Capacitor) and Android testing. The PWA manifest alone is not an APK.


## Added in this update
Private one-to-one text conversations, notifications for follows/likes/comments/messages, and a Premium interest page are included. The Premium page does NOT process payments. M-Pesa integration, global currencies, licensed music, production hosting, HTTPS, and native Android APK packaging are not included.

Before public launch, add CSRF protection, rate limiting, message blocking/reporting, privacy controls, account deletion, secure backups, HTTPS, and a production database/server. Test only with accounts you control.
