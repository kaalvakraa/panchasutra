# webview_windows 0.4.0, with its wheel fixed

A copy of https://pub.dev/packages/webview_windows 0.4.0 (BSD-3-Clause, see LICENSE) without its example and tests.
Two changes. The first, in `windows/webview.cc` (`SendScroll`) and `windows/webview.h`:

- one notch of the mouse wheel moves the page by one notch, not five;
- the wheel goes to what is under the mouse, not to the page's top left corner, so side lists, menus and charts scroll;
- fractions of a step are kept, so slow touchpad scrolling works.

The second, in `windows/webview_bridge.cc`, `webview_bridge.h` and `webview_windows_plugin.cc`: when the app quits with a page
open, the bridge no longer calls Flutter's messenger after the engine is gone (that crashed the app at every exit).
