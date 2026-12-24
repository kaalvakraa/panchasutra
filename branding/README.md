# Panchasutra logo files

- `source/panchasutra_logo_original.jpg`: the owner's original artwork (not shipped in the installer).
- `branding/logo_*.png`: the full circular logo, transparent outside the circle (1024, 512, 256, 128 px).
- `branding/mark_*.png`: the bull's head in a gold ring, for anything 64 px or smaller, where the full logo's text can't be read.
- `windows/app_icon.ico`: 16 to 64 px use the mark; 128 and 256 px use the full logo. Goes to `flutter_app/windows/runner/resources/`.
- `windows/tray_icon.ico`: the mark, 16 to 64 px. Goes to `flutter_app/assets/`.
- `installer/`: Inno Setup wizard images at 100% and 200% display scaling.
- `web/`: favicon and app icons for the pages in `web/`.
- `android/`: launcher icons for the `panchasutra-android` branch.

See `docs/prompts/panchasutra-v0.3.md`, part 1, for where each file goes.
