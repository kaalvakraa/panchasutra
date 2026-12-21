# Panchasutra for Android

The Android app is the same Panchasutra as on Windows: the Flutter screens in `flutter_app/lib` and the Python
engine from the repository root (`engine.py`, `app.py`, `ps/`, `lab/`, `sm/`, `sx/`, `web/`). On a phone the engine
runs inside the app: [Chaquopy](https://chaquo.com/chaquopy/) (MIT licence) carries Python 3.12, numpy and pandas
into the APK, and `pboot` (in `app/src/main/python`) unpacks the engine into the app's private storage and starts
`engine.main` on a background thread. It serves the screens at `http://127.0.0.1:8810` exactly as on a computer.

## Build

```
python3 tools/android/pack_engine.py          # packs the engine into app/src/main/python/pboot/engine.zip
cd flutter_app
flutter build apk --release                    # both arm64-v8a (phones) and x86_64 (emulators)
flutter build apk --release -Pps.abis=arm64-v8a   # phones only, about half the size
```

GitHub Actions does this on every push to `panchasutra-android` (workflow "Android app"), then installs the APK on
an Android 14 emulator, opens every section and keeps the pictures (artifact `android-emulator-walk`).

## Pieces

| File | What it does |
|---|---|
| `app/src/main/kotlin/.../EngineHost.kt` | starts Python and the engine once per app run |
| `app/src/main/kotlin/.../EngineService.kt` | foreground service: keeps scanning with the app closed on a trading day until the end-of-day scan is saved (the Windows tray setting), notification with Quit |
| `app/src/main/kotlin/.../MainActivity.kt` | channel `panchasutra/engine` for the Flutter side: start, quit, battery and notification settings, open or share an exported file |
| `lib/host.dart`, `lib/android_web.dart` | the Flutter side: start-up, Market Lab and the stock chart in Android's WebView |

## Signing

Without `android/key.properties` the APK is signed with `app/sideload.p12` (password `panchasutra`), kept in the
repository on purpose so every build installs over the last one. It is fine for installing the app yourself. Before
giving the app to other people or uploading it to Google Play, make your own key and add `android/key.properties`:

```
storeFile=/path/to/your.jks
storePassword=...
keyAlias=...
keyPassword=...
```

A phone that has the sideload build must uninstall it once before a build with another key installs (data is lost).
