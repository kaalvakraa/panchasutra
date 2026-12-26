#include "flutter_window.h"

#include <wtsapi32.h>

#include <cstdlib>
#include <optional>
#include <string>

#include "flutter/generated_plugin_registrant.h"

namespace {
// GUID_CONSOLE_DISPLAY_STATE and GUID_POWER_SAVING_STATUS (winnt.h), spelled out so no GUID library is needed.
const GUID kDisplayState = {0x6fe69556, 0x704a, 0x47a0, {0x8f, 0x24, 0xc2, 0x8d, 0x93, 0x6f, 0xda, 0x47}};
const GUID kPowerSaving = {0xe00958c0, 0xc213, 0x4ace, {0xac, 0x77, 0xfe, 0xcc, 0xed, 0x2e, 0xee, 0xa5}};

// Windows 11 efficiency mode (EcoQoS) for this process: on while the window is hidden, off while it is shown.
void SetEfficiency(bool on) {
  PROCESS_POWER_THROTTLING_STATE s{};
  s.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
  s.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
  s.StateMask = on ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0;
  ::SetProcessInformation(::GetCurrentProcess(), ProcessPowerThrottling, &s, sizeof(s));
}
}  // namespace

FlutterWindow::FlutterWindow(const flutter::DartProject& project)
    : project_(project) {}

// Close the window while this object is still whole. window_manager's destroy() only ends the message loop, so the window
// is still open here; left to the base class, the members would go first, and the closing window's last messages would
// reach a half-deleted Flutter view. That crashed the app at every quit (and Windows showed "Not Responding" while it
// wrote the crash report).
FlutterWindow::~FlutterWindow() { Destroy(); }

bool FlutterWindow::OnCreate() {
  if (!Win32Window::OnCreate()) {
    return false;
  }

  RECT frame = GetClientArea();

  // The size here must match the window dimensions to avoid unnecessary surface
  // creation / destruction in the startup path.
  flutter_controller_ = std::make_unique<flutter::FlutterViewController>(
      frame.right - frame.left, frame.bottom - frame.top, project_);
  // Ensure that basic setup of the controller was successful.
  if (!flutter_controller_->engine() || !flutter_controller_->view()) {
    return false;
  }
  RegisterPlugins(flutter_controller_->engine());
  SetChildContent(flutter_controller_->view()->GetNativeWindow());

  system_ = std::make_unique<flutter::MethodChannel<flutter::EncodableValue>>(
      flutter_controller_->engine()->messenger(), "panchasutra/system",
      &flutter::StandardMethodCodec::GetInstance());
  system_->SetMethodCallHandler([this](const flutter::MethodCall<flutter::EncodableValue>& call,
                                       std::unique_ptr<flutter::MethodResult<flutter::EncodableValue>> result) {
    if (call.method_name() == "setEfficiency") {
      const auto* on = std::get_if<bool>(call.arguments());
      SetEfficiency(on != nullptr && *on);
      result->Success();
    } else if (call.method_name() == "inject") {
      // test builds only (PANCHASUTRA_TEST=1): the CPU check fakes a locked session, which a CI runner cannot do
      char* test = nullptr;
      size_t n = 0;
      const bool allowed = _dupenv_s(&test, &n, "PANCHASUTRA_TEST") == 0 && test != nullptr && std::string(test) == "1";
      free(test);
      const auto* m = std::get_if<flutter::EncodableMap>(call.arguments());
      if (allowed && m != nullptr) {
        auto k = m->find(flutter::EncodableValue("kind"));
        auto v = m->find(flutter::EncodableValue("value"));
        if (k != m->end() && v != m->end()) {
          Notify(std::get<std::string>(k->second).c_str(), std::get<std::string>(v->second).c_str());
        }
      }
      result->Success();
    } else {
      result->NotImplemented();
    }
  });
  ::WTSRegisterSessionNotification(GetHandle(), NOTIFY_FOR_THIS_SESSION);
  display_note_ = ::RegisterPowerSettingNotification(GetHandle(), &kDisplayState, DEVICE_NOTIFY_WINDOW_HANDLE);
  saver_note_ = ::RegisterPowerSettingNotification(GetHandle(), &kPowerSaving, DEVICE_NOTIFY_WINDOW_HANDLE);

  flutter_controller_->engine()->SetNextFrameCallback([&]() {
    this->Show();
  });

  // Flutter can complete the first frame before the "show window" callback is
  // registered. The following call ensures a frame is pending to ensure the
  // window is shown. It is a no-op if the first frame hasn't completed yet.
  flutter_controller_->ForceRedraw();

  return true;
}

void FlutterWindow::Notify(const char* kind, const char* value) {
  if (!system_) return;
  system_->InvokeMethod("event", std::make_unique<flutter::EncodableValue>(flutter::EncodableMap{
                                     {flutter::EncodableValue("kind"), flutter::EncodableValue(std::string(kind))},
                                     {flutter::EncodableValue("value"), flutter::EncodableValue(std::string(value))}}));
}

void FlutterWindow::OnDestroy() {
  ::WTSUnRegisterSessionNotification(GetHandle());
  if (display_note_) ::UnregisterPowerSettingNotification(display_note_);
  if (saver_note_) ::UnregisterPowerSettingNotification(saver_note_);
  display_note_ = saver_note_ = nullptr;
  system_ = nullptr;
  if (flutter_controller_) {
    flutter_controller_ = nullptr;
  }

  Win32Window::OnDestroy();
}

LRESULT
FlutterWindow::MessageHandler(HWND hwnd, UINT const message,
                              WPARAM const wparam,
                              LPARAM const lparam) noexcept {
  // Give Flutter, including plugins, an opportunity to handle window messages.
  if (flutter_controller_) {
    std::optional<LRESULT> result =
        flutter_controller_->HandleTopLevelWindowProc(hwnd, message, wparam,
                                                      lparam);
    if (result) {
      return *result;
    }
  }

  switch (message) {
    case WM_FONTCHANGE:
      if (flutter_controller_) flutter_controller_->engine()->ReloadSystemFonts();
      break;
    case WM_WTSSESSION_CHANGE:
      if (wparam == WTS_SESSION_LOCK) Notify("session", "locked");
      if (wparam == WTS_SESSION_UNLOCK) Notify("session", "unlocked");
      break;
    case WM_POWERBROADCAST:
      if (wparam == PBT_POWERSETTINGCHANGE && lparam != 0) {
        const auto* p = reinterpret_cast<const POWERBROADCAST_SETTING*>(lparam);
        const DWORD v = p->DataLength >= sizeof(DWORD) ? *reinterpret_cast<const DWORD*>(p->Data) : 1;
        if (IsEqualGUID(p->PowerSetting, kDisplayState)) Notify("display", v == 0 ? "off" : v == 2 ? "dimmed" : "on");
        if (IsEqualGUID(p->PowerSetting, kPowerSaving)) Notify("saver", v ? "on" : "off");
      } else if (wparam == PBT_APMSUSPEND) {
        Notify("power", "suspend");
      } else if (wparam == PBT_APMRESUMEAUTOMATIC) {
        Notify("power", "resume");
      }
      break;
  }

  return Win32Window::MessageHandler(hwnd, message, wparam, lparam);
}
