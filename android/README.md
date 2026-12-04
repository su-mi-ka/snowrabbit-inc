# grok.inc — Android app (WebView wrapper)

An installable phone app that opens the grok.inc board full screen. It keeps
the board's login cookie, navigates history with Back, and opens links to other
hosts in the system browser. Only `https://` addresses are loaded.

The server address is **not** stored in this source tree. Give it at build time
or type it on the first launch; it is kept in the app's private preferences.
Long-press the launcher icon → "Change server" to change it later.

## Password saving

After a sign-in typed by hand succeeds, the phone's password manager (Android
Credential Manager, e.g. Google Password Manager) offers to save it. When the
board shows its login screen again, the app offers the saved password once and
signs in with it. If the saved password is refused (changed on the server), the
app stops offering it until the next start, so a sign-in never loops. Phones
without a password manager, and WebViews too old for origin-limited scripts,
simply sign in by hand as before.

How it works: `app/src/main/assets/grokinc-login.js` is injected into the
board's origin only, with a message bridge `grokincApp` limited to the same
origin. The script finds the login screen by the ids `login`, `username`,
`password` and `login-btn`, and learns the result from the page's
`POST /api/login` (JSON `{"username","password"}`). If you rebuild the login
screen, keep these; `tests/test_android_login_bridge.py` turns red if they move.

Password managers usually tie an app's saved passwords to its package and
signing key, so a build signed with a different key (for example debug →
release) may not be offered a password saved by the other; if so, sign in by
hand once and save again.

## Completion-report notifications

When an agent finishes a turn with a final answer, the board files a report
(`GET /api/reports`). The app checks for unread reports in the background with its
own login cookie and posts one notification per new report: who (the named agent it
works for), what (the task) and the first words of the answer. Tapping opens the app.

- Android 13+ asks once for the notification permission when the app opens.
- Checks run about every 3 minutes while the phone allows it, with a 15-minute
  periodic check as a fallback (WorkManager). Battery saving can delay them; the
  board keeps every report, so nothing is lost.
- The first check only remembers what is already unread, so old reports do not
  flood the phone. Not signed in or no network: nothing happens.

## Build

Requirements: JDK 17, Android SDK (platform 35, build-tools 35.0.0), Gradle 8.x.

```bat
set ANDROID_HOME=C:\path\to\android-sdk
cd android
gradle assembleDebug -PgrokincUrl=https://your-board.example/
```

Output: `android/.build/app/outputs/apk/debug/app-debug.apk`
(build output goes to the hidden `.build/` folder so generated files never enter
the shipping-file audit in `tools/release_audit.py`).

Install on a phone with USB debugging on: `adb install -r app-debug.apk`.

## Files

- `app/src/main/java/works/snowrabbit/grokinc/MainActivity.kt` — the whole app
- `app/src/main/res/` — strings (en, ja), dark theme, adaptive icon (same palette as `public/icon.svg`), launcher shortcut
- `app/build.gradle.kts` — reads `-PgrokincUrl` into `BuildConfig.DEFAULT_URL`

Package id: `works.snowrabbit.grokinc` (SnowRabbit Works).
