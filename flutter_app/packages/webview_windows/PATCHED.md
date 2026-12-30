# webview_windows 0.4.0, with its wheel fixed

A copy of https://pub.dev/packages/webview_windows 0.4.0 (BSD-3-Clause, see LICENSE) without its example and tests.
Two changes. The first, in `windows/webview.cc` (`SetScrollDelta`), `windows/webview.h` and `lib/src/webview.dart`:

- one notch of the mouse wheel moves the page by one notch, not five;
- the wheel goes to what is under the mouse, not to the page's top left corner, so side lists, menus and charts scroll;
- small steps go through as they are, so slow touchpad scrolling works;
- the turn goes through the browser's own input command (`Input.dispatchMouseEvent`): WebView2's `SendMouseInput` dropped
  every wheel turn that was not at the page's top left corner, so the wheel did nothing;
- with `glide: true` a notch is spread over a few frames, so the page does not jump;
- Windows' "one screen at a time" setting scrolls most of a screen (it came out as nothing).

The second, in `windows/webview_bridge.cc`, `webview_bridge.h` and `webview_windows_plugin.cc`: when the app quits with a page
open, the bridge no longer calls Flutter's messenger after the engine is gone (that crashed the app at every exit).
