# Ship Gate for Android

A native Android app (Expo, React Native) that hosts the Ship Gate phone page. The screen you see is the web page served at `<base>/phone`, loaded in a `react-native-webview`. The app does not redraw it natively, and a small line at the top says so.

What the native shell adds:

- Launcher icon and name "Ship Gate", light ground `#eef1f4`, dark status bar icons.
- Deep links: `shipgate://gate/<id>` and `https://<service host>/phone?gate=<id>` open `/phone?gate=<id>` (that gate only). `shipgate://phone` opens the plain page. Other links are ignored.
- Mic: Android asks for `RECORD_AUDIO` the first time a gate rings. When the page asks for the mic (`getUserMedia`, Gemini Live mode only), the web view grants it only if Android already granted the permission (react-native-webview asks first if not).
- Media plays without a tap (`mediaPlaybackRequiresUserAction={false}`) so call audio can start.
- A small script reads the page's `#app[data-phase]` and posts it to the app. While a gate rings (`paged`) the phone vibrates (stops after 30 s or when the phase changes). While a call is open the screen stays on (`expo-keep-awake`).
- Hardware back goes back inside the web view, then exits.
- If the service cannot be reached (network error, 5xx, web view crash) the app shows an offline screen with "Try again" instead of a blank page.
- Only the configured origin loads inside the app. Other links open in the browser.

Honest limits: spoken answers through the page's browser speech path were not tested inside the app (Android web views often lack Web Speech recognition). The typed answer field works. When the server enables Gemini Live, tapping "Hear why" or "Continue" starts a Live session, which is a paid call; the page labels which mode is real. The release APK is signed with the debug key, so Play Protect asks about it on install.

## Configure

`EXPO_PUBLIC_SHIPGATE_URL` sets the service origin at build time (no path, no trailing slash). Default: `https://ship-gate-387831123481.us-central1.run.app`. The https deep-link host in `app.json` is that default host; change both if you move the service.

## Build an APK locally

Needs Node 22, JDK 17 and the Android SDK.

```bash
cd ship-gate/packages/mobile-expo
npm ci
npm run typecheck
export JAVA_HOME=/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home
export ANDROID_HOME=$HOME/Library/Android/sdk
npx expo prebuild --platform android --clean     # android/ is generated and gitignored
cd android && ./gradlew assembleRelease
# APK: android/app/build/outputs/apk/release/app-release.apk (signed with the debug key; for testing only)
adb install -r app/build/outputs/apk/release/app-release.apk
```

Open a gate by link: `adb shell am start -a android.intent.action.VIEW -d "shipgate://gate/<id>"`.

## Checks

```bash
node --experimental-strip-types checks/shellLinks.check.ts   # link parsing and allowed origin
```

## How it was tested

Tested on a Nothing A059 against the live Cloud Run service, 3 Dec 2026, with one release (`ship demo-payments`): splash and launcher icon, idle page, a ringing gate (vibration seen in `dumpsys vibrator_manager`, `KEEP_SCREEN_ON` set while the call was open and cleared after the hold), the mic permission prompt on the first ring, `shipgate://gate/<id>`, an unknown id (the page shows NOT FOUND, so the id is pinned), the https `/phone?gate=` link, a typed reason through the keyboard key, the reviewer verdict ("Reason passed"), a hold (server status `held`), hardware back (exits to the launcher), and the offline screen with Try again (a build with `EXPO_PUBLIC_SHIPGATE_URL=https://ship-gate-offline.invalid`). No crash in logcat. Screenshots are kept outside the repo. Not tested: go, the readback and the ship tool, Gemini Live, back inside web-view history (the page is one screen, so there was no history to go back through).

## Old prototype

`legacy/ScriptedPrototype.tsx` and `src/` (api, voice relay, local listen, scripted lines) are the earlier scripted phone screen. The app no longer runs them. They stay because the backend tests and `checks/` still read them.
