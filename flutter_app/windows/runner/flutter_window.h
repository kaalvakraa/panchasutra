#ifndef RUNNER_FLUTTER_WINDOW_H_
#define RUNNER_FLUTTER_WINDOW_H_

#include <flutter/dart_project.h>
#include <flutter/flutter_view_controller.h>
#include <flutter/method_channel.h>
#include <flutter/standard_method_codec.h>

#include <memory>

#include "win32_window.h"

// A window that does nothing but host a Flutter view.
class FlutterWindow : public Win32Window {
 public:
  // Creates a new FlutterWindow hosting a Flutter view running |project|.
  explicit FlutterWindow(const flutter::DartProject& project);
  virtual ~FlutterWindow();

 protected:
  // Win32Window:
  bool OnCreate() override;
  void OnDestroy() override;
  LRESULT MessageHandler(HWND window, UINT const message, WPARAM const wparam,
                         LPARAM const lparam) noexcept override;

 private:
  // The project to run.
  flutter::DartProject project_;

  // The Flutter instance hosted by this window.
  std::unique_ptr<flutter::FlutterViewController> flutter_controller_;

  // "panchasutra/system": the app asks for efficiency mode while it is hidden; the window tells the app when the
  // session locks, the display goes off, battery saver changes or the PC sleeps (lib/presence.dart).
  std::unique_ptr<flutter::MethodChannel<flutter::EncodableValue>> system_;
  HPOWERNOTIFY display_note_ = nullptr;
  HPOWERNOTIFY saver_note_ = nullptr;
  void Notify(const char* kind, const char* value);
};

#endif  // RUNNER_FLUTTER_WINDOW_H_
