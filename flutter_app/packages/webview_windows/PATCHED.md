# webview_windows 0.4.0, with its wheel fixed

A copy of https://pub.dev/packages/webview_windows 0.4.0 (BSD-3-Clause, see LICENSE) without its example and tests.
One change, in `windows/webview.cc` (`SendScroll`) and `windows/webview.h`:

- one notch of the mouse wheel moves the page by one notch, not five;
- the wheel goes to what is under the mouse, not to the page's top left corner, so side lists, menus and charts scroll;
- fractions of a step are kept, so slow touchpad scrolling works.
